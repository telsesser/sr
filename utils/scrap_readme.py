#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import time
import base64
import sqlite3
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from dotenv import load_dotenv

load_dotenv()

# ===== Config =====
DB_PATH = Path("datos/state.db")
REPO_COL = "repo"  # "owner/name"
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
MAX_WORKERS = 5  # cantidad de requests en paralelo

# ===== HTTP =====
SESSION = requests.Session()
SESSION.headers.update(
    {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {GITHUB_TOKEN}" if GITHUB_TOKEN else "",
    }
)

# ===== SQL =====
SQL_SELECT_PENDING = f"""
    SELECT r.id_repo, r.{REPO_COL}
    FROM repos AS r
    LEFT JOIN repos_readmes rr
        ON rr.id_repo = r.id_repo
       AND rr.readme IS NOT NULL  -- solo consideramos "procesado" si tiene README no nulo
    WHERE rr.id_repo IS NULL
    ORDER BY r.id_repo;
"""

SQL_CREATE_READMES = """
CREATE TABLE IF NOT EXISTS repos_readmes (
    id_repo    INTEGER PRIMARY KEY
               REFERENCES repos(id_repo) ON DELETE CASCADE,
    readme     TEXT,
    fetched_at INTEGER
);
"""

SQL_UPSERT_README = """
INSERT INTO repos_readmes (id_repo, readme, fetched_at)
VALUES (?, ?, ?)
ON CONFLICT(id_repo) DO UPDATE SET
    readme = excluded.readme,
    fetched_at = excluded.fetched_at;
"""


def ensure_readmes_table(conn: sqlite3.Connection) -> None:
    conn.execute(SQL_CREATE_READMES)
    conn.commit()


def handle_rate_limit(response: requests.Response) -> None:
    """
    Si nos pegamos contra el rate limit (403 + Remaining=0), esperamos hasta reset.
    """
    if (
        response.status_code == 403
        and response.headers.get("X-RateLimit-Remaining") == "0"
    ):
        reset = int(response.headers.get("X-RateLimit-Reset", "0"))
        wait = max(0, reset - int(time.time())) + 1
        print(f"[rate-limit] Esperando {wait} s hasta reset...")
        time.sleep(wait)


def fetch_readme(owner: str, name: str) -> str | None:
    """
    Devuelve el README como texto plano (UTF-8) o None si no hay.
    Usa el endpoint REST /repos/{owner}/{name}/readme.
    """
    url = f"https://api.github.com/repos/{owner}/{name}/readme"
    r = SESSION.get(url, timeout=60)

    if r.status_code == 404:
        # repo sin README
        return None

    # Si estamos rate-limited, esperamos y reintentamos una vez
    if r.status_code == 403 and r.headers.get("X-RateLimit-Remaining") == "0":
        handle_rate_limit(r)
        r = SESSION.get(url, timeout=60)

    if r.status_code == 404:
        return None

    r.raise_for_status()

    data = r.json()
    content = data.get("content")
    encoding = data.get("encoding")

    if not content or encoding != "base64":
        return None

    try:
        raw = base64.b64decode(content)
        text = raw.decode("utf-8", errors="replace")
        return text.strip()
    except Exception:
        return None


def worker(item: tuple[int, str, str]):
    """
    Worker para ThreadPoolExecutor.
    Devuelve (id_repo, readme, error_info).
    error_info es None si no hubo error, o (full_name, Exception) si falló.
    """
    id_repo, owner, name = item
    full_name = f"{owner}/{name}"
    try:
        readme = fetch_readme(owner, name)
        return id_repo, readme, None
    except Exception as e:
        return id_repo, None, (full_name, e)


def main():
    if not DB_PATH.exists():
        raise FileNotFoundError(DB_PATH)

    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA journal_mode=OFF;")
    conn.execute("PRAGMA synchronous=OFF;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    conn.execute("PRAGMA cache_size=-200000;")

    ensure_readmes_table(conn)

    rows = conn.execute(SQL_SELECT_PENDING).fetchall()
    print(f"Repos pendientes para README: {len(rows):,}")

    work: list[tuple[int, str, str]] = []
    for id_repo, full in rows:
        if not full or "/" not in full:
            continue
        owner, name = full.split("/", 1)
        work.append((id_repo, owner, name))

    if not work:
        print("Nada pendiente.")
        conn.close()
        return

    ok = 0
    skipped = 0

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        futures = {ex.submit(worker, item): item for item in work}

        total = len(futures)
        for idx, fut in enumerate(as_completed(futures), start=1):
            id_repo, readme, error = fut.result()

            if error is not None:
                full_name, e = error
                print(f"[{idx}/{total}] ERROR {full_name}: {e}")
                skipped += 1
            else:
                with conn:
                    conn.execute(
                        SQL_UPSERT_README,
                        (id_repo, readme, int(time.time())),
                    )
                ok += 1

            if idx % 100 == 0:
                print(
                    f"Procesados: {idx:,} de {total:,} "
                    f"(ok: {ok:,}, omitidos: {skipped:,})"
                )

    conn.close()
    print(f"Listo. READMEs descargados: {ok:,}  | omitidos: {skipped:,}")


if __name__ == "__main__":
    main()
