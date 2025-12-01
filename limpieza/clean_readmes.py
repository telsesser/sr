#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import sqlite3
import re
from pathlib import Path
import time

# ===== Config =====
DB_PATH = Path("datos/state.db")

# Solo procesar READMEs cuyo tamaño supere este mínimo
MIN_LENGTH_TO_PROCESS = 1000  # ajústalo a gusto (p.ej. 5000, 20000)

# Longitud máxima que querés guardar (tras limpiar imágenes)
MAX_CHARS = 10_000  # None para no truncar

# Cantidad de filas a procesar antes de hacer commit
BATCH_SIZE = 500

# Si querés probar sin escribir en la DB, poné esto en True
DRY_RUN = False

# ===== Regex para limpieza =====

# Cualquier imagen: <a ...><img ...></a>  o  <img ...>  o  ![alt](url)
IMG_ANY_RE = re.compile(
    r"<a\b[^>]*>\s*<img\b[^>]*>\s*</a>|" r"<img\b[^>]*>|" r"!\[[^\]]*\]\([^)]+\)",
    re.IGNORECASE,
)

# Secciones típicas de sponsors/backers/contributors
SPONSOR_SECTION_RE = re.compile(
    r"(?:^|\n)#+\s*(sponsors?|backers?|supporters?|contributors?)\b[\s\S]*?(?=^#|\Z)",
    re.IGNORECASE | re.MULTILINE,
)


def keep_first_image_remove_rest(text: str) -> str:
    """
    Deja solo la primera imagen (cualquier tipo de match en IMG_ANY_RE)
    y elimina todas las demás.
    """
    if not text:
        return text

    out = []
    last_idx = 0
    count = 0

    for m in IMG_ANY_RE.finditer(text):
        out.append(text[last_idx : m.start()])

        if count == 0:
            # conservar la primera imagen
            out.append(m.group(0))
            count += 1
        # si no es la primera, simplemente la salteamos

        last_idx = m.end()

    out.append(text[last_idx:])
    return "".join(out)


def remove_sponsor_sections(text: str) -> str:
    """
    Elimina secciones cuyo título sea Sponsors / Backers / Contributors / Supporters.
    """
    if not text:
        return text
    text = SPONSOR_SECTION_RE.sub("\n", text)
    # Compactar saltos de línea en exceso
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()


def truncate_text(text: str, max_chars: int | None) -> str:
    if max_chars is None or not text:
        return text
    if len(text) <= max_chars:
        return text

    truncated = text[:max_chars]

    # Intentar no cortar en medio de una línea
    last_nl = truncated.rfind("\n")
    if (
        last_nl > max_chars * 0.8
    ):  # solo si la última NL está razonablemente cerca del final
        truncated = truncated[:last_nl]

    truncated = truncated.rstrip() + "\n\n[... contenido truncado ...]\n"
    return truncated


def process_readme(text: str) -> str:
    """
    Pipeline de limpieza:
      1) Dejar solo la primera imagen
      2) Remover secciones de sponsors/backers/contributors
      3) Truncar a MAX_CHARS
    """
    if not text:
        return text

    cleaned = keep_first_image_remove_rest(text)
    cleaned = remove_sponsor_sections(cleaned)
    cleaned = truncate_text(cleaned, MAX_CHARS)
    return cleaned


def main():
    if not DB_PATH.exists():
        raise FileNotFoundError(DB_PATH)

    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA journal_mode=OFF;")
    conn.execute("PRAGMA synchronous=OFF;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    conn.execute("PRAGMA cache_size=-200000;")

    # Seleccionar solo los readmes no nulos y relativamente grandes
    sql_select = """
        SELECT id_repo, readme
        FROM repos_readmes
        WHERE readme IS NOT NULL
          AND LENGTH(readme) >= ?
        ORDER BY id_repo;
    """

    rows = conn.execute(sql_select, (MIN_LENGTH_TO_PROCESS,)).fetchall()
    total = len(rows)
    print(f"READMEs a procesar (>= {MIN_LENGTH_TO_PROCESS} chars): {total:,}")

    if total == 0:
        conn.close()
        return

    sql_update = "UPDATE repos_readmes SET readme = ? WHERE id_repo = ?"

    processed = 0
    unchanged = 0
    total_before = 0
    total_after = 0

    t0 = time.time()

    for idx, (id_repo, readme) in enumerate(rows, start=1):
        if readme is None:
            continue

        original = readme
        total_before += len(original)

        new_text = process_readme(original)
        total_after += len(new_text)

        if new_text == original:
            unchanged += 1
        else:
            processed += 1
            if not DRY_RUN:
                conn.execute(sql_update, (new_text, id_repo))

        if not DRY_RUN and idx % BATCH_SIZE == 0:
            conn.commit()
            print(
                f"[{idx}/{total}] commit parcial | procesados: {processed:,} | sin cambios: {unchanged:,}"
            )

    if not DRY_RUN:
        conn.commit()
        print("Actualizaciones en tabla confirmadas (COMMIT).")
        print("Ejecutando VACUUM para compactar la base (puede tardar)...")
        conn.execute("VACUUM;")
        conn.close()
    else:
        conn.close()

    elapsed = time.time() - t0

    print(f"\nTerminado en {elapsed:0.1f} s")
    print(f"Filas procesadas (cambios): {processed:,}")
    print(f"Filas sin cambios: {unchanged:,}")
    print(f"Tamaño total antes: {total_before:,} chars")
    print(f"Tamaño total después: {total_after:,} chars")
    if total_before > 0:
        ratio = total_after / total_before
        print(f"Relación después/antes: {ratio:0.2f} (bajó ~{(1-ratio)*100:0.1f}%)")


if __name__ == "__main__":
    main()
