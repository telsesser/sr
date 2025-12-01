#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import time
import sqlite3
import requests
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()


# ========= Config =========
DB_PATH = Path("datos/state.db")  # tu base
REPO_COL = "repo"  # columna repo  en 'repos'
BATCH_SLEEP = 0.1  # pausa entre requests
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
print(GITHUB_TOKEN)

# ========= SQL =========
DDL = """
PRAGMA journal_mode=OFF;
PRAGMA synchronous=OFF;
PRAGMA temp_store=MEMORY;
PRAGMA cache_size=-200000;

CREATE TABLE IF NOT EXISTS languages (
  id_language   INTEGER PRIMARY KEY,
  name          TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS repo_languages (
  id_repo       INTEGER NOT NULL,
  id_language   INTEGER NOT NULL,
  bytes         INTEGER NOT NULL,
  PRIMARY KEY (id_repo, id_language),
  FOREIGN KEY (id_language) REFERENCES languages(id_language)
);

CREATE INDEX IF NOT EXISTS idx_repo_languages_repo ON repo_languages(id_repo);
"""

SQL_UPSERT_LANGUAGE = """
INSERT INTO languages(name) VALUES (?)
ON CONFLICT(name) DO NOTHING;
"""

SQL_GET_LANGUAGE_ID = "SELECT id_language FROM languages WHERE name = ?;"

SQL_UPSERT_REPO_LANG = """
INSERT INTO repo_languages(id_repo, id_language, bytes)
VALUES (?, ?, ?)
ON CONFLICT(id_repo, id_language) DO UPDATE SET bytes=excluded.bytes;
"""

SQL_CLEAR_REPO_LANGS = "DELETE FROM repo_languages WHERE id_repo = ?;"

SQL_SELECT_REPOS = f"SELECT id_repo,  {REPO_COL} FROM repos ORDER BY id_repo;"

# ========= HTTP =========
SESSION = requests.Session()
HEADERS = {"Accept": "application/vnd.github+json"}
if GITHUB_TOKEN:
    HEADERS["Authorization"] = f"Bearer {GITHUB_TOKEN}"


def github_languages(repo: str):
    url = f"https://api.github.com/repos/{repo}/languages"
    r = SESSION.get(url, headers=HEADERS, timeout=30)
    # manejo de rate limit
    print(r.headers.get("X-RateLimit-Remaining"))
    if r.status_code == 403 and r.headers.get("X-RateLimit-Remaining") == "0":
        reset = int(r.headers.get("X-RateLimit-Reset", "0"))
        wait = max(0, reset - int(time.time())) + 1
        time.sleep(wait)
        r = SESSION.get(url, headers=HEADERS, timeout=30)
    if r.status_code == 404:
        return {}  # repo inexistente/renombrado
    r.raise_for_status()
    return r.json()  # { "Python": 1234, "C": 567, ... }


# ========= Core =========
def ensure_schema(conn: sqlite3.Connection):
    with conn:
        for stmt in filter(None, DDL.split(";")):
            s = stmt.strip()
            if s:
                conn.execute(s + ";")


def upsert_language(conn: sqlite3.Connection, name: str) -> int:
    with conn:
        conn.execute(SQL_UPSERT_LANGUAGE, (name,))
        row = conn.execute(SQL_GET_LANGUAGE_ID, (name,)).fetchone()
        return int(row[0])


def save_repo_languages(conn: sqlite3.Connection, id_repo: int, data: dict):
    with conn:
        conn.execute(SQL_CLEAR_REPO_LANGS, (id_repo,))
        for lang, nbytes in data.items():
            lid = upsert_language(conn, lang)
            conn.execute(SQL_UPSERT_REPO_LANG, (id_repo, lid, int(nbytes)))


def repo_already_processed(conn: sqlite3.Connection, id_repo: int) -> bool:
    r = conn.execute(
        "SELECT 1 FROM repo_languages WHERE id_repo = ? LIMIT 1", (id_repo,)
    ).fetchone()
    return r is not None


def main():
    if not DB_PATH.exists():
        raise FileNotFoundError(DB_PATH)

    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("PRAGMA foreign_keys=ON;")
    ensure_schema(conn)

    repos = conn.execute(SQL_SELECT_REPOS).fetchall()
    print(f"Repos a procesar: {len(repos):,}")

    ok = 0
    skip = 0
    for i, (id_repo, repo) in enumerate(repos, 1):
        if i % 20 == 0:
            print(f"{i}/{len(repos)} procesados")

        if repo_already_processed(conn, id_repo):
            skip += 1
            print(f"Ya procesado: {repo}")
            continue
        try:
            data = github_languages(repo)
            print(f"{repo}  |  {len(data):,} lenguajes")
            save_repo_languages(conn, id_repo, data)
            ok += 1
        except requests.HTTPError as e:
            # 451/410/403 repos privados o removidos
            skip += 1
        except Exception as e:
            skip += 1
        if (ok + skip) % 100 == 0:
            print(f"Procesados: {ok:,}  |  omitidos: {skip:,}")
        time.sleep(BATCH_SLEEP)

    conn.close()
    print(f"Listo. Guardados: {ok:,}  |  omitidos: {skip:,}")


if __name__ == "__main__":
    main()
