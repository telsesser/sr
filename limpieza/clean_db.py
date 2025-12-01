#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import re
import time
import shutil
import sqlite3
from pathlib import Path
from datetime import datetime, timedelta

# ==========================
# CONFIGURACIÓN (Editá acá)
# ==========================

SRC_PATH = Path("datos/state_0.db")
DST_PATH = Path("datos/state.db")
OVERWRITE_DEST = True  # Si existe state.db, lo sobreescribe

# PRAGMAs para velocidad (solo destino)
PRAGMAS = {
    "journal_mode": "OFF",
    "synchronous": "OFF",
    "temp_store": "MEMORY",
    "cache_size": "-200000",  # ~200 MB
    "locking_mode": "EXCLUSIVE",
    "foreign_keys": "OFF",
    "count_changes": "OFF",
    "busy_timeout": "5000",
}

# Índices auxiliares para acelerar borrados (solo destino).
# En tu esquema, "forks" no tiene índice por id_repo, lo agregamos.
CREATE_HELPER_INDEXES = False

# --- Pasos de limpieza (ON/OFF) ---
STEP_DELETE_UNPROCESSED_REPOS = True
STEP_DELETE_LOW_STARS_REPOS = True
STEP_DELETE_BY_FORKS = True  # activalo si querés
STEP_DELETE_BY_WATCHERS = True  # activalo si querés
STEP_DELETE_BY_UPDATED_CUTOFF = True  # activalo si querés
STEP_DELETE_LOW_INTERACTION = (
    False  # activalo si querés (sum stargazers+contributors+issues+forks)
)
STEP_DELETE_ORPHAN_USERS = False  # borra usuarios sin interacciones (seguro)
STEP_DELETE_UNPROCESSED_USERS = True
STEP_STRIP_TIMESTAMPS = False


# Umbrales
STARS_CUTOFF = 5000  # Repos con stars < 50 se borran en el Paso 2
FORKS_CUTOFF = 200  # (si activás STEP_DELETE_BY_FORKS)
WATCHERS_CUTOFF = 10  # (si activás STEP_DELETE_BY_WATCHERS)
UPDATED_SINCE_DAYS = 365  # (si activás STEP_DELETE_BY_UPDATED_CUTOFF)
INTERACTION_MIN = 10  # (si activás STEP_DELETE_LOW_INTERACTION)
MIN_INTERACTIONS_TABLES = 100


# Usuarios: borra solo HUÉRFANOS (no referenciados) y además con:
USER_MAX_STARS = 0  # y processed=0
DELETE_BOT_USERS = False  # si True, también elimina bots huérfanos (usa heurística simple "bot" en el nombre)

# VACUUM final (compactación). Es costoso pero deja el archivo chico.
RUN_VACUUM_AT_END = True

# ==========================
# UTILIDADES
# ==========================


def size_mb(path: Path) -> float:
    try:
        return os.path.getsize(path) / (1024 * 1024)
    except FileNotFoundError:
        return 0.0


def connect_sqlite(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA case_sensitive_like = OFF;")
    # Aplicamos PRAGMAs
    for k, v in PRAGMAS.items():
        conn.execute(f"PRAGMA {k}={v};")
    return conn


def print_counts(conn: sqlite3.Connection, title=""):
    def _count(sql):
        return conn.execute(sql).fetchone()[0]

    repos_all = _count("SELECT COUNT(*) FROM repos")
    users_all = _count("SELECT COUNT(*) FROM users")
    s_count = _count("SELECT COUNT(*) FROM stargazers")
    c_count = _count("SELECT COUNT(*) FROM contributors")
    i_count = _count("SELECT COUNT(*) FROM issues")
    f_count = _count("SELECT COUNT(*) FROM forks")

    print(f"\n== {title} ==" if title else "")
    print(f"repos:        {repos_all:,}")
    print(f"users:        {users_all:,}")
    print(f"stargazers:   {s_count:,}")
    print(f"contributors: {c_count:,}")
    print(f"issues:       {i_count:,}")
    print(f"forks:        {f_count:,}")


def report_table_sizes(conn: sqlite3.Connection, title=""):
    try:
        page_size = conn.execute("PRAGMA page_size").fetchone()[0]
        page_count = conn.execute("PRAGMA page_count").fetchone()[0]
        total_bytes = page_size * page_count

        if title:
            print(f"\n== {title} ==")

        rows = conn.execute(
            """
            SELECT COALESCE(m.tbl_name, s.name) AS table_name,
                   SUM(s.pgsize) AS bytes
            FROM dbstat s
            LEFT JOIN sqlite_master m
                   ON m.name = s.name AND m.type = 'index'
            WHERE s.name NOT LIKE 'sqlite_%'
            GROUP BY COALESCE(m.tbl_name, s.name)
            ORDER BY bytes DESC;
        """
        ).fetchall()

        acc = 0
        print("[Tamaños por tabla]")
        for name, b in rows:
            acc += b
            print(
                f"  {name:14s} {b / (1024*1024):9.1f} MB  ({(b/total_bytes)*100:5.1f}%)"
            )

        if total_bytes > acc:
            other = total_bytes - acc
            print(
                f"  [otros]       {other / (1024*1024):9.1f} MB  ({(other/total_bytes)*100:5.1f}%)"
            )

        print(
            f"  TOTAL DB      {total_bytes / (1024*1024):9.1f} MB  (page {page_size} B, {page_count} pages)"
        )
    except sqlite3.OperationalError as e:
        # Fallback si 'dbstat' no está disponible en tu build de SQLite
        print("\n[AVISO] No se pudo usar 'dbstat' para tamaños por tabla.")
        print(f"  Motivo: {e}")
        page_size = conn.execute("PRAGMA page_size").fetchone()[0]
        page_count = conn.execute("PRAGMA page_count").fetchone()[0]
        total_bytes = page_size * page_count
        print(
            f"  Tamaño total DB: {total_bytes/(1024*1024):.1f} MB (sin desglose por tabla)"
        )


def make_helper_indexes(conn: sqlite3.Connection):
    # Índices que ayudan a borrar por id_repo
    # (stargazers/contributors/issues ya tienen PK con id_repo como primera columna,
    # pero crearlos de todos modos no es necesario. forks SÍ lo necesita.)
    stmts = ["CREATE INDEX IF NOT EXISTS idx_forks_repo ON forks(id_repo);"]
    for s in stmts:
        conn.execute(s)


def delete_by_repo_subquery(conn: sqlite3.Connection, subquery: str, params=()):
    """
    Borra en las tablas hijas por id_repo usando el subquery dado,
    y finalmente en repos.
    """
    t0 = time.time()
    with conn:
        # Hijas primero
        conn.execute(f"DELETE FROM stargazers   WHERE id_repo IN ({subquery})", params)
        conn.execute(f"DELETE FROM contributors WHERE id_repo IN ({subquery})", params)
        conn.execute(f"DELETE FROM issues       WHERE id_repo IN ({subquery})", params)
        conn.execute(f"DELETE FROM forks        WHERE id_repo IN ({subquery})", params)
        # Repos
        conn.execute(f"DELETE FROM repos        WHERE id_repo IN ({subquery})", params)
    dt = time.time() - t0
    print(f"  -> Borrado por repos en {dt:.2f}s")


def delete_orphan_users(conn: sqlite3.Connection, user_max_stars=0, delete_bots=False):
    """
    Borra usuarios NO REFERENCIADOS en ninguna tabla (huérfanos),
    que además cumplan processed=0 y stars_count <= user_max_stars.
    Si delete_bots=True, también filtra por 'bot' en el username (heurística),
    pero SIEMPRE manteniendo la condición de 'no referenciado'.
    """
    base_orphans = """
        SELECT u.id_user
        FROM users u
        LEFT JOIN (SELECT DISTINCT id_user FROM stargazers) s ON s.id_user = u.id_user
        LEFT JOIN (SELECT DISTINCT id_user FROM contributors) c ON c.id_user = u.id_user
        LEFT JOIN (SELECT DISTINCT id_user FROM issues)      i ON i.id_user = u.id_user
        LEFT JOIN (SELECT DISTINCT id_user FROM forks)       f ON f.id_user = u.id_user
        WHERE s.id_user IS NULL
          AND c.id_user IS NULL
          AND i.id_user IS NULL
          AND f.id_user IS NULL
          AND u.processed = 0
          AND u.stars_count <= ?
    """
    params = [user_max_stars]

    if delete_bots:
        # Heurística simple: nombre contiene "bot" (minúscula)
        # Nota: usamos LIKE para no depender de regexp.
        base_orphans += " AND LOWER(u.user) LIKE '%bot%'"

    with conn:
        conn.execute(f"DELETE FROM users WHERE id_user IN ({base_orphans})", params)


def strip_timestamps(conn: sqlite3.Connection):
    print("  Eliminando columnas 'timestamp' de stargazers y forks…")
    try:
        # Intento con DROP COLUMN (SQLite ≥ 3.35)
        with conn:
            conn.execute("ALTER TABLE stargazers DROP COLUMN timestamp;")
            conn.execute("ALTER TABLE forks DROP COLUMN timestamp;")
        print("  -> Hecho con ALTER TABLE DROP COLUMN.")
    except sqlite3.OperationalError:
        # Fallback compatible: recrear tablas sin la columna
        print("  -> ALTER no disponible; recreando tablas…")
        with conn:
            # stargazers: (id_repo, id_user) PK(id_repo,id_user)
            conn.execute(
                """
                CREATE TABLE stargazers_new (
                    id_repo INTEGER,
                    id_user INTEGER,
                    PRIMARY KEY (id_repo, id_user)
                );
            """
            )
            conn.execute(
                """
                INSERT INTO stargazers_new (id_repo, id_user)
                SELECT id_repo, id_user FROM stargazers;
            """
            )
            conn.execute("DROP TABLE stargazers;")
            conn.execute("ALTER TABLE stargazers_new RENAME TO stargazers;")

            # forks: (id_repo, id_user, id_fork) PK(id_fork)
            conn.execute(
                """
                CREATE TABLE forks_new (
                    id_repo INTEGER,
                    id_user INTEGER,
                    id_fork INTEGER,
                    PRIMARY KEY (id_fork)
                );
            """
            )
            conn.execute(
                """
                INSERT INTO forks_new (id_repo, id_user, id_fork)
                SELECT id_repo, id_user, id_fork FROM forks;
            """
            )
            conn.execute("DROP TABLE forks;")
            conn.execute("ALTER TABLE forks_new RENAME TO forks;")

            # Re-crear índice auxiliar si lo usás
            conn.execute("CREATE INDEX IF NOT EXISTS idx_forks_repo ON forks(id_repo);")
        print("  -> Hecho recreando tablas.")


# ==========================
# PIPELINE
# ==========================


def main():
    if False:
        print("=== Limpieza incremental de base (SQLite) ===")
        print(f"Origen:  {SRC_PATH}  ({size_mb(SRC_PATH):,.1f} MB)")
        print(f"Destino: {DST_PATH}  (se sobrescribe: {OVERWRITE_DEST})")

        if not SRC_PATH.exists():
            raise FileNotFoundError(f"No existe {SRC_PATH}")

        if DST_PATH.exists() and not OVERWRITE_DEST:
            raise FileExistsError(
                f"{DST_PATH} ya existe. Seteá OVERWRITE_DEST=True o borrá el archivo."
            )

        # 1) Copiar la DB completa
        t0 = time.time()
        DST_PATH.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SRC_PATH, DST_PATH)
        print(
            f"Copiado inicial OK en {time.time()-t0:.2f}s — tamaño destino: {size_mb(DST_PATH):,.1f} MB"
        )

    # 2) Conectar destino y configurar
    conn = connect_sqlite(DST_PATH)
    if CREATE_HELPER_INDEXES:
        print("Creando índices auxiliares…")
        make_helper_indexes(conn)
    report_table_sizes(conn, title="Tamaño por tabla (inicio)")

    print_counts(conn, title="Estado inicial (destino)")

    # ============ PASO 1: borrar repos no procesados ============
    if STEP_DELETE_UNPROCESSED_REPOS:
        print("\n[Paso 1] Borrar repos no procesados (repos.processed = 0)…")
        # Preview
        prev = conn.execute(
            "SELECT COUNT(*) FROM repos WHERE processed = 0"
        ).fetchone()[0]
        print(f"  Candidatos: {prev:,} repos")
        if prev > 0:
            delete_by_repo_subquery(
                conn, "SELECT id_repo FROM repos WHERE processed = 0"
            )
            print_counts(conn, title="Después Paso 1")

    # ============ PASO 2: borrar repos con pocas estrellas ============
    if STEP_DELETE_LOW_STARS_REPOS:
        print(f"\n[Paso 2] Borrar repos con stars < {STARS_CUTOFF}…")
        prev = conn.execute(
            "SELECT COUNT(*) FROM repos WHERE stars < ?", (STARS_CUTOFF,)
        ).fetchone()[0]
        print(f"  Candidatos: {prev:,} repos")
        if prev > 0:
            delete_by_repo_subquery(
                conn, "SELECT id_repo FROM repos WHERE stars < ?", (STARS_CUTOFF,)
            )
            print_counts(conn, title="Después Paso 2")

    # ============ PASO 3A: por forks (opcional) ============
    if STEP_DELETE_BY_FORKS:
        print(f"\n[Paso 3A] Borrar repos con forks < {FORKS_CUTOFF}…")
        prev = conn.execute(
            "SELECT COUNT(*) FROM repos WHERE forks < ?", (FORKS_CUTOFF,)
        ).fetchone()[0]
        print(f"  Candidatos: {prev:,} repos")
        if prev > 0:
            delete_by_repo_subquery(
                conn, "SELECT id_repo FROM repos WHERE forks < ?", (FORKS_CUTOFF,)
            )
            print_counts(conn, title="Después Paso 3A")

    # ============ PASO 3B: por watchers (opcional) ============
    if STEP_DELETE_BY_WATCHERS:
        print(f"\n[Paso 3B] Borrar repos con watchers < {WATCHERS_CUTOFF}…")
        prev = conn.execute(
            "SELECT COUNT(*) FROM repos WHERE watchers < ?", (WATCHERS_CUTOFF,)
        ).fetchone()[0]
        print(f"  Candidatos: {prev:,} repos")
        if prev > 0:
            delete_by_repo_subquery(
                conn, "SELECT id_repo FROM repos WHERE watchers < ?", (WATCHERS_CUTOFF,)
            )
            print_counts(conn, title="Después Paso 3B")

    # ============ PASO 3C: por updated_at (opcional) ============
    if STEP_DELETE_BY_UPDATED_CUTOFF:
        cutoff_ts = int(
            (datetime.utcnow() - timedelta(days=UPDATED_SINCE_DAYS)).timestamp()
        )
        print(
            f"\n[Paso 3C] Borrar repos con updated_at < {cutoff_ts} (>{UPDATED_SINCE_DAYS} días sin update)…"
        )
        prev = conn.execute(
            "SELECT COUNT(*) FROM repos WHERE updated_at < ?", (cutoff_ts,)
        ).fetchone()[0]
        print(f"  Candidatos: {prev:,} repos")
        if prev > 0:
            delete_by_repo_subquery(
                conn, "SELECT id_repo FROM repos WHERE updated_at < ?", (cutoff_ts,)
            )
            print_counts(conn, title="Después Paso 3C")

    # ============ PASO 3D: por interacción total (opcional) ============
    if STEP_DELETE_LOW_INTERACTION:
        print(f"\n[Paso 3D] Borrar repos con interacción total < {INTERACTION_MIN}…")
        subq = f"""
            WITH s AS (SELECT id_repo, COUNT(*) c FROM stargazers GROUP BY id_repo),
                 c AS (SELECT id_repo, COUNT(*) c FROM contributors GROUP BY id_repo),
                 i AS (SELECT id_repo, COUNT(*) c FROM issues      GROUP BY id_repo),
                 f AS (SELECT id_repo, COUNT(*) c FROM forks       GROUP BY id_repo)
            SELECT r.id_repo
            FROM repos r
            LEFT JOIN s USING(id_repo)
            LEFT JOIN c USING(id_repo)
            LEFT JOIN i USING(id_repo)
            LEFT JOIN f USING(id_repo)
            WHERE COALESCE(s.c,0) + COALESCE(c.c,0) + COALESCE(i.c,0) + COALESCE(f.c,0) < ?
        """
        prev = conn.execute(
            f"SELECT COUNT(*) FROM ({subq})", (INTERACTION_MIN,)
        ).fetchone()[0]
        print(f"  Candidatos: {prev:,} repos")
        if prev > 0:
            delete_by_repo_subquery(conn, subq, (INTERACTION_MIN,))
            print_counts(conn, title="Después Paso 3D")

    print(
        f"\n[Extra] Borrar stargazers y forks con apariciones < {MIN_INTERACTIONS_TABLES}"
    )
    with conn:
        conn.execute(
            f"""
            DELETE FROM stargazers
            WHERE id_user IN (
                SELECT id_user FROM stargazers GROUP BY id_user HAVING COUNT(*) < {MIN_INTERACTIONS_TABLES}
            )
        """
        )
        conn.execute(
            f"""
            DELETE FROM forks
            WHERE id_user IN (
                SELECT id_user FROM forks GROUP BY id_user HAVING COUNT(*) < {MIN_INTERACTIONS_TABLES}
            )
        """
        )

    # ============ PASO 4bis: borrar usuarios con processed=0 ============
    if STEP_DELETE_UNPROCESSED_USERS:
        print("\n[Paso 4bis] Borrar usuarios con processed = 0…")
        before = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        with conn:
            conn.execute("DELETE FROM users WHERE processed = 0")
        after = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        print(f"  Usuarios borrados (processed=0): {before - after:,}")
        print_counts(conn, title="Después Paso 4bis")

    # ============ PASO 4: borrar usuarios huérfanos ============
    if STEP_DELETE_ORPHAN_USERS:
        print(
            "\n[Paso 4] Borrar usuarios huérfanos sin interacciones (processed=0 y stars_count <= USER_MAX_STARS)…"
        )
        before = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        delete_orphan_users(
            conn, user_max_stars=USER_MAX_STARS, delete_bots=DELETE_BOT_USERS
        )
        after = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        print(f"  Usuarios borrados: {before - after:,}")
        print_counts(conn, title="Después Paso 4")
    # ============ PASO 5: eliminar timestamps para achicar tablas ============
    if STEP_STRIP_TIMESTAMPS:
        print("\n[Paso 5] Strip de columnas 'timestamp' en stargazers y forks…")
        strip_timestamps(conn)
        if STEP_STRIP_TIMESTAMPS:
            report_table_sizes(
                conn, title="Tamaño por tabla (después de strip timestamps)"
            )

    # Tamaños
    conn.close()
    print(f"\nTamaño final (antes de VACUUM): {size_mb(DST_PATH):,.1f} MB")

    if RUN_VACUUM_AT_END:
        print("Ejecutando VACUUM (puede tardar)…")
        t_vac = time.time()
        # VACUUM reescribe en el mismo archivo; es costoso pero compacta a tope.
        conn2 = sqlite3.connect(str(DST_PATH))
        conn2.execute("VACUUM;")
        conn2.close()
        print(
            f"VACUUM listo en {time.time()-t_vac:.2f}s — tamaño final: {size_mb(DST_PATH):,.1f} MB"
        )
    print("\n✅ Limpieza terminada.")


if __name__ == "__main__":
    main()
