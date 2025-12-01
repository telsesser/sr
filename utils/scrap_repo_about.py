#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import time
import json
import sqlite3
import requests
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# ===== Config =====
DB_PATH = Path("datos/state.db")
REPO_COL = "repo"  # "owner/name"
ABOUT_COL = "about"  # columna en 'repos'
BATCH_SIZE = 100  # seguro con GitHub GraphQL
PAUSE = 0.2
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")

# ===== HTTP =====
SESSION = requests.Session()
SESSION.headers.update(
    {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {GITHUB_TOKEN}" if GITHUB_TOKEN else "",
    }
)
GRAPHQL_URL = "https://api.github.com/graphql"

# ===== SQL =====
SQL_SELECT_REPOS = f"SELECT id_repo, {REPO_COL} FROM repos ORDER BY id_repo;"
SQL_TBLINFO = "PRAGMA table_info(repos);"
SQL_ADD_ABOUT = f"ALTER TABLE repos ADD COLUMN {ABOUT_COL} TEXT;"
SQL_HAS_ABOUT = (
    f"SELECT 1 FROM repos WHERE id_repo = ? AND {ABOUT_COL} IS NOT NULL LIMIT 1;"
)
SQL_UPDATE_ABOUT = f"UPDATE repos SET {ABOUT_COL} = ? WHERE id_repo = ?;"


def ensure_about_column(conn: sqlite3.Connection):
    cols = {r[1] for r in conn.execute(SQL_TBLINFO)}
    if ABOUT_COL not in cols:
        conn.execute(SQL_ADD_ABOUT)
        conn.commit()


def repo_already_processed(conn: sqlite3.Connection, id_repo: int) -> bool:
    return conn.execute(SQL_HAS_ABOUT, (id_repo,)).fetchone() is not None


def _qstr(s: str) -> str:
    # escape minimal para GraphQL strings
    return s.replace("\\", "\\\\").replace('"', '\\"')


def build_query(batch):
    """
    batch: lista de (alias, owner, name)
    Devuelve string GraphQL.
    """
    fields = []
    for alias, owner, name in batch:
        fields.append(
            f"""{alias}: repository(owner:"{_qstr(owner)}", name:"{_qstr(name)}") {{
  description
}}"""
        )
    fields_joined = "\n".join(fields)
    return f"""query {{
  rateLimit {{ cost remaining resetAt }}
  {fields_joined}
}}"""


def github_repo_about_batch(pairs):
    """
    pairs: lista [(alias, owner, name)]
    return: dict alias -> description or None
    """
    q = build_query(pairs)
    r = SESSION.post(GRAPHQL_URL, json={"query": q}, timeout=60)
    # Rate limit HTTP-side fallback
    if r.status_code == 403 and r.headers.get("X-RateLimit-Remaining") == "0":
        reset = int(r.headers.get("X-RateLimit-Reset", "0"))
        wait = max(0, reset - int(time.time())) + 1
        time.sleep(wait)
        r = SESSION.post(GRAPHQL_URL, json={"query": q}, timeout=60)

    r.raise_for_status()
    payload = r.json()

    # errores por item: GraphQL los incluye con "path"
    errors = payload.get("errors") or []
    per_alias_error = set()
    for e in errors:
        path = e.get("path") or []
        if path:
            per_alias_error.add(path[0])

    data = payload.get("data") or {}
    out = {}
    for alias, _, _ in pairs:
        node = data.get(alias)
        if node is None or alias in per_alias_error:
            out[alias] = None
        else:
            desc = node.get("description")
            if isinstance(desc, str):
                desc = " ".join(desc.strip().split())
                out[alias] = desc if desc else None
            else:
                out[alias] = None
    return out, (data.get("rateLimit") if "rateLimit" in data else None)


def main():
    if not DB_PATH.exists():
        raise FileNotFoundError(DB_PATH)

    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA journal_mode=OFF;")
    conn.execute("PRAGMA synchronous=OFF;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    conn.execute("PRAGMA cache_size=-200000;")

    ensure_about_column(conn)

    rows = conn.execute(SQL_SELECT_REPOS).fetchall()
    print(f"Repos: {len(rows):,}")

    # preparar lista de trabajo
    work = []
    for id_repo, full in rows:
        if not full or "/" not in full:
            continue
        if repo_already_processed(conn, id_repo):
            continue
        owner, name = full.split("/", 1)
        alias = f"r{id_repo}"
        work.append((id_repo, alias, owner, name))

    print(f"Pendientes: {len(work):,}")
    ok = 0
    skipped = 0

    # procesar en batches GraphQL
    for i in range(0, len(work), BATCH_SIZE):
        chunk = work[i : i + BATCH_SIZE]
        pairs = [(alias, owner, name) for (id_repo, alias, owner, name) in chunk]
        try:
            results, rl = github_repo_about_batch(pairs)
        except Exception as e:
            skipped += len(chunk)
            time.sleep(PAUSE)
            continue

        with conn:
            for id_repo, alias, _, _ in chunk:
                about = results.get(alias)
                print(about)
                conn.execute(SQL_UPDATE_ABOUT, (about, id_repo))
                ok += 1

        if (ok + skipped) % 500 == 0:
            print(f"Actualizados: {ok:,}  | omitidos: {skipped:,}")

        # respetar límites
        time.sleep(PAUSE)

        if isinstance(rl, dict):
            rem = rl.get("remaining")
            cost = rl.get("cost")
            if rem is not None and cost is not None and rem < (cost * 2 + 5):
                # cerca del límite, pausar hasta reset
                reset_at = rl.get("resetAt")
                # pausa conservadora 60 s si no podemos parsear resetAt
                time.sleep(60)

    conn.close()
    print(f"Listo. Actualizados: {ok:,}  | omitidos: {skipped:,}")


if __name__ == "__main__":
    main()
