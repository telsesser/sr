import sqlite3
import os
import random
import logging
from typing import List, Dict, Optional, Tuple, AsyncGenerator
import traceback
import requests
import json
import metricas
import os
from dotenv import load_dotenv
import emoji
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
import sys


import numpy as np
from sklearn.model_selection import KFold


# DATABASE_FILE = os.path.dirname(os.path.abspath("__file__")) + "/datos/qll.db"
# DATABASE_FILE = os.path.dirname(__file__) + "/datos/state.db"
DATABASE_FILE = os.path.dirname(__file__) + "/datos/state_t.db"

###

load_dotenv(os.path.dirname(__file__) + ".env")
GITHUB_TOKEN = "xxx"

HEADERS = {"Authorization": f"Bearer {GITHUB_TOKEN}"}


# Definimos la URL de la api
BASE_URL = "https://api.github.com"
GRAPHQL_URL = "https://api.github.com/graphql"


def sql_execute(query, params=None):
    con = sqlite3.connect(DATABASE_FILE)
    cur = con.cursor()
    if params:
        res = cur.execute(query, params)
    else:
        res = cur.execute(query)

    con.commit()
    con.close()
    return res


def sql_select(query, params=None):
    con = sqlite3.connect(DATABASE_FILE)
    con.row_factory = sqlite3.Row  # esto es para que devuelva registros en el fetchall
    cur = con.cursor()
    if params:
        res = cur.execute(query, params)
    else:
        res = cur.execute(query)
    ret = res.fetchall()
    con.close()
    return ret


###
def github_request(url, params=None):
    resp = requests.get(url, headers=HEADERS, params=params)
    print(resp.url)

    # Extraer información de rate limit
    ratelimit = {
        "limit": resp.headers.get("X-RateLimit-Limit"),
        "remaining": resp.headers.get("X-RateLimit-Remaining"),
        "reset": resp.headers.get("X-RateLimit-Reset"),
    }

    if resp.ok:
        return resp.json(), ratelimit
    else:
        raise Exception(f"Error {resp.status_code}: {resp.text}")


def get_paginated(url, params=None):
    results = []
    page = 1
    while url:
        params = params or {}
        params["per_page"] = 100
        data, ratelimit = github_request(url, params=params)

        if data is None:
            print(f"❌ Error en página {page}")
            break
        results.extend(data)

        # Manejar links de paginación
        links = requests.get(url, headers=HEADERS, params=params).headers.get(
            "Link", ""
        )
        next_url = None
        last_page = None
        for part in links.split(","):
            if 'rel="next"' in part:
                next_url = part[part.find("<") + 1 : part.find(">")]
            if 'rel="last"' in part:
                last_page = part[part.find("&page=") + 6 : part.find(">")]
        url = next_url
        page += 1

    return results


def github_graphql(query: str, variables: Dict = None) -> Dict:
    """Ejecuta una consulta GraphQL en la API de GitHub"""
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Content-Type": "application/json",
    }
    resp = requests.post(
        GRAPHQL_URL, json={"query": query, "variables": variables}, headers=headers
    )
    print(resp.text)

    # Extraer info de rate limit (si existe)
    ratelimit = {
        "limit": resp.headers.get("X-RateLimit-Limit"),
        "remaining": resp.headers.get("X-RateLimit-Remaining"),
        "reset": resp.headers.get("X-RateLimit-Reset"),
    }

    if resp.status_code == 200:
        data = resp.json()
        if "errors" in data:
            raise Exception(f"GraphQL error: {data['errors']}")
        return data["data"], ratelimit
    else:
        raise Exception(f"Error {resp.status_code}: {resp.text}")


def get_user_rest_id(login: str, token: str) -> int:
    r = requests.get(
        f"https://api.github.com/users/{login}",
        headers={"Authorization": f"Bearer {token}"},
    )
    r.raise_for_status()
    return r.json()["id"]


def process_single_user(
    user: str, get_data: bool
) -> Tuple[Dict, List[Dict], List[Dict]]:
    """Procesa un usuario: perfil, starred repos y repos propios usando GraphQL"""
    logging.info(f"👤 Procesando usuario: {user}")
    data = None
    if get_data:
        query = """
        query($login: String!) {
        user(login: $login) {
            login
            name
            bio
            avatarUrl
            company
            location
            websiteUrl  
            id
            repositories(first: 100, orderBy: {field: STARGAZERS, direction: DESC}) {
            nodes {
                name
                description
                stargazerCount
                url
                updatedAt
                languages(first: 5, orderBy: {field: SIZE, direction: DESC}) {
                nodes {
                    name
                }
                }
            }
            }
            starredRepositories(first: 100, orderBy: {field: STARRED_AT, direction: DESC}) {
            nodes {
                nameWithOwner
                description
                stargazerCount
                url
                languages(first: 5, orderBy: {field: SIZE, direction: DESC}) {
                nodes {
                    name
                }
                }
            }
            }
        }
        }
        """

        data, ratelimit = github_graphql(query, variables={"login": user})
        if "errors" in data:
            print(data["errors"])
            raise Exception(data["errors"])
        if not data["user"]:
            raise Exception("Not Found")

    id_user = crear_usuario(user)

    return data, id_user


def crear_usuario(user: str):
    # 1) existe ya?
    row = sql_select("SELECT id_user FROM users WHERE user = ?", [user])
    if row:
        return [i["id_user"] for i in row][0]

    # 2) no existe → saco id original REST
    rest_id = get_user_rest_id(user, GITHUB_TOKEN)

    # 3) inserto
    sql_execute(
        "INSERT INTO users(id_user,user) VALUES (?,?) ON CONFLICT DO NOTHING;",
        [rest_id, user],
    )
    return rest_id


def check_user(user):
    return process_single_user(user)


def insertar_stars(id_user, id_repo):
    query = f"INSERT INTO stargazers(id_user, id_repo) VALUES (?, ?) ON CONFLICT DO NOTHING;"  # si el rating existia lo actualizo
    sql_execute(query, [id_user, id_repo])


def insert_fork(id_user, id_repo, id_fork):
    query = f"INSERT INTO forks(id_user, id_repo, id_fork) VALUES (?,?,?) ON CONFLICT DO NOTHING;"
    sql_execute(query, [id_user, id_repo, id_fork])


def insert_contributors(id_user, id_repo, commits):
    query = f"INSERT INTO contributors(id_user, id_repo, commits) VALUES (?, ?, ?) ON CONFLICT DO NOTHING;"
    sql_execute(query, [id_user, id_repo, commits])


def insert_issues(id_user, id_repo, timestamp):
    query = f"INSERT INTO issues(id_user, id_repo, timestamp) VALUES (?, ?, ?) ON CONFLICT DO NOTHING;"
    sql_execute(query, [id_user, id_repo, timestamp])


def reset_usuario(id_user):
    query = f"DELETE FROM stargazers WHERE id_user = ?;"
    sql_execute(query, [id_user])
    query = f"DELETE FROM forks WHERE id_user = ?;"
    sql_execute(query, [id_user])
    query = f"DELETE FROM contributors WHERE id_user = ?;"
    sql_execute(query, [id_user])
    query = f"DELETE FROM issues WHERE id_user = ?;"
    sql_execute(query, [id_user])
    query = f"DELETE FROM repos_vistos WHERE id_user = ?;"
    sql_execute(query, [id_user])


def obtener_repo(id_repo):
    query = "SELECT * FROM repos WHERE id_repo = ?;"
    repo = sql_select(query, [id_repo])[0]
    return repo


def repos_vistos(id_user):
    query = f"SELECT DISTINCT id_repo FROM repos_vistos WHERE id_user = ?"
    repos = sql_select(query, [id_user])
    return [i["id_repo"] for i in repos]


def repos_starred(id_user):
    query = f"SELECT id_repo FROM stargazers WHERE id_user = ?"
    rows = sql_select(query, [id_user])
    return [i["id_repo"] for i in rows]


def cant_repos_starred(id_user):
    query = f"SELECT count(*) AS cant FROM stargazers WHERE id_user = ?"
    rows = sql_select(query, [id_user])
    return rows[0]["cant"]


def cant_repos_vistos(id_user):
    query = f"SELECT count(*) AS cant FROM repos_vistos WHERE id_user = ?"
    rows = sql_select(query, [id_user])
    return rows[0]["cant"]


def repos_forkeados(id_user):
    query = f"SELECT id_repo FROM forks WHERE id_user = ?"
    rows = sql_select(query, [id_user])
    return [i["id_repo"] for i in rows]


def repos_contribuidos(id_user):
    query = f"SELECT DISTINCT id_repo FROM contributors WHERE id_user = ?"
    rows = sql_select(query, [id_user])
    return [i["id_repo"] for i in rows]


def repos_issueados(id_user):
    query = f"SELECT DISTINCT id_repo FROM issues WHERE id_user = ?"
    rows = sql_select(query, [id_user])
    return [i["id_repo"] for i in rows]


def repos_interactuados(id_user):
    repos = (
        repos_starred(id_user)
        + repos_forkeados(id_user)
        + repos_contribuidos(id_user)
        + repos_issueados(id_user)
        + repos_vistos(id_user)
    )
    return list(set(repos))


def repos_valorados(id_user):
    repos = (
        repos_starred(id_user)
        + repos_forkeados(id_user)
        + repos_contribuidos(id_user)
        + repos_issueados(id_user)
    )
    return list(set(repos))


def repos_interactuados_dict(id_user):
    repos_stars = set(repos_starred(id_user))
    repos_forked = set(repos_forkeados(id_user))
    repos_cont = set(repos_contribuidos(id_user))
    repos_issues = set(repos_issueados(id_user))
    vistos = set(repos_vistos(id_user))

    all_repos = repos_stars | repos_forked | repos_cont | repos_issues | vistos

    result = {}

    for repo_id in all_repos:
        result[repo_id] = {
            "star": 1 if repo_id in repos_stars else 0,
            "fork": 1 if repo_id in repos_forked else 0,
            "contrib": 1 if repo_id in repos_cont else 0,
            "issue": 1 if repo_id in repos_issues else 0,
        }

    return result


def relevancia_repos_interactuados(id_user, id_repos):
    w_star = 1.0
    w_fork = 2.0
    w_issue = 2.0
    w_contrib = 3.0

    repos_interactuados = repos_interactuados_dict(id_user)

    res = []
    default = {"star": 0, "fork": 0, "issue": 0, "contrib": 0}

    for repo_id in id_repos:
        info = repos_interactuados.get(repo_id, default)
        score = (
            info["star"] * w_star
            + info["fork"] * w_fork
            + info["issue"] * w_issue
            + info["contrib"] * w_contrib
        )
        res.append(score)

    return res


def repos_no_interactuados(id_user, repos_interactuados):
    query = f"SELECT id_repo FROM repos WHERE id_repo NOT IN ({','.join(['?']*len(repos_interactuados))})"
    repos = sql_select(query, repos_interactuados)
    return [i["id_repo"] for i in repos]


import emoji


LANG_DEVICON_SLUGS = {
    "Python": "python",
    "JavaScript": "javascript",
    "TypeScript": "typescript",
    "Java": "java",
    "C": "c",
    "C++": "cplusplus",
    "C#": "csharp",
    "Go": "go",
    "Rust": "rust",
    "PHP": "php",
    "Ruby": "ruby",
    "Swift": "swift",
    "Kotlin": "kotlin",
    "Shell": "bash",
    "HTML": "html5",
    "CSS": "css3",
    "Markdown": "markdown",
}


def devicon_logo_url(lang_name: str) -> str:
    """
    Devuelve la URL del SVG en Devicon para el lenguaje dado,
    o None si no lo conocemos.
    """
    if not lang_name:
        return None
    slug = LANG_DEVICON_SLUGS.get(lang_name)
    if not slug:
        return None

    # Patrón oficial de Devicon vía jsDelivr
    # https://cdn.jsdelivr.net/gh/devicons/devicon@latest/icons/<slug>/<slug>-original.svg
    return f"https://cdn.jsdelivr.net/gh/devicons/devicon@latest/icons/{slug}/{slug}-original.svg"


def datos_repos(id_repos):
    if not id_repos:
        return []

    placeholders = ",".join(["?"] * len(id_repos))

    query = f"""
        SELECT
            r.*,
            l.name AS main_language
        FROM repos r
        LEFT JOIN (
            -- Lenguaje dominante por repo (más bytes)
            SELECT rl1.id_repo, rl1.id_language
            FROM repo_languages rl1
            JOIN (
                SELECT id_repo, MAX(bytes) AS max_bytes
                FROM repo_languages
                GROUP BY id_repo
            ) m
              ON m.id_repo = rl1.id_repo
             AND m.max_bytes = rl1.bytes
        ) dom
          ON dom.id_repo = r.id_repo
        LEFT JOIN languages l
          ON l.id_language = dom.id_language
        WHERE r.id_repo IN ({placeholders})
    """

    repos = sql_select(query, id_repos)
    repos = [dict(r) for r in repos]

    for r in repos:
        # Emojis en about
        about = r.get("about")
        if about:
            r["about"] = emoji.emojize(about, language="alias")

        # Logo del lenguaje principal usando Devicon
        lang = r.get("main_language")
        r["main_language_logo_url"] = devicon_logo_url(lang)

    return repos


def repos_no_vistos(id_user):
    query = f"SELECT id_repo FROM repos WHERE id_repo NOT IN (SELECT id_repo FROM repos_vistos WHERE id_user = ?)"
    repos = sql_select(query, [id_user])
    return [i["id_repo"] for i in repos]


def insertar_vistos(id_repos, id_user):
    query = f"INSERT INTO repos_vistos(id_repo, id_user) VALUES {', '.join(['(?, ?)']*len(id_repos))} ON CONFLICT DO NOTHING;"
    sql_execute(
        query, [i for pair in zip(id_repos, [id_user] * len(id_repos)) for i in pair]
    )
    return


def get_repo_readme(id_repo: int) -> str | None:
    query = """
        SELECT readme
        FROM repos_readmes
        WHERE id_repo = ?
    """
    rows = sql_select(query, [id_repo])
    if not rows:
        return None
    return rows[0]["readme"]


###


def init():
    print("BEGIN: índices base")
    import sqlite3, itertools, collections, time

    if True:
        # 1) Índices mínimos (si no están)
        print("INDEX: base")
        sql_execute(
            "CREATE INDEX IF NOT EXISTS idx_stgz_user_repo ON stargazers(id_user, id_repo);"
        )
        sql_execute(
            "CREATE INDEX IF NOT EXISTS idx_forks_user_repo  ON forks(id_user, id_repo);"
        )
        sql_execute(
            "CREATE INDEX IF NOT EXISTS idx_issues_user_repo ON issues(id_user, id_repo);"
        )
        sql_execute(
            "CREATE INDEX IF NOT EXISTS idx_contr_user_repo  ON contributors(id_user, id_repo);"
        )

        # 2) Tabla auxiliar compacta user->repos (distintos)
        print("AUX: aux_user_repos")
        sql_execute("DROP TABLE IF EXISTS aux_user_repos;")
        sql_execute(
            """
            CREATE TABLE aux_user_repos AS
            SELECT DISTINCT id_user, id_repo
            FROM stargazers
            ORDER BY id_user, id_repo;
        """
        )
        sql_execute(
            "CREATE INDEX IF NOT EXISTS idx_aux_ur_user ON aux_user_repos(id_user);"
        )

        # 3) Contar co-stars en memoria por usuario y escribir resultado
        print("BUILD: pares_de_repos en memoria")
        t0 = time.time()
        conn = sqlite3.connect(DATABASE_FILE)
        cur = conn.cursor()

        # stream ordenado por usuario para no cargar todo en RAM
        cur.execute(
            "SELECT id_user, id_repo FROM aux_user_repos ORDER BY id_user, id_repo;"
        )

        pair_counter = collections.Counter()
        curr_user = None
        bucket = []

        processed_users = 0
        for id_user, id_repo in cur:
            if curr_user is None:
                curr_user = id_user
            if id_user != curr_user:
                # procesa usuario anterior
                if bucket:
                    r = bucket  # ya viene ordenado y sin duplicados por SELECT
                    pair_counter.update(itertools.combinations(r, 2))
                bucket = []
                curr_user = id_user
                processed_users += 1
                if processed_users % 10000 == 0:
                    print(
                        f"  users procesados: {processed_users:,} | pares únicos: {len(pair_counter):,}"
                    )

            bucket.append(id_repo)

        # flush final
        if bucket:
            pair_counter.update(itertools.combinations(bucket, 2))

        print(
            f"DONE stream. users≈{processed_users:,}, pares únicos={len(pair_counter):,}, t={time.time()-t0:.1f}s"
        )

        # 4) Filtrar por umbral y escribir a SQLite por lotes
        THRESH = 5
        print(f"FILTER & WRITE: count_stars > {THRESH}")
        conn.execute("DROP TABLE IF EXISTS pares_de_repos;")
        conn.execute(
            """
            CREATE TABLE pares_de_repos (
                id_repo_1 INTEGER NOT NULL,
                id_repo_2 INTEGER NOT NULL,
                count_stars INTEGER NOT NULL,
                count_forked INTEGER NOT NULL DEFAULT 0,
                count_issues INTEGER NOT NULL DEFAULT 0,
                count_contributors INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (id_repo_1, id_repo_2)
            );
        """
        )
        insert_sql = "INSERT INTO pares_de_repos (id_repo_1, id_repo_2, count_stars) VALUES (?, ?, ?);"

        batch = []
        written = 0
        for (a, b), c in pair_counter.items():
            if c > THRESH:
                batch.append((a, b, int(c)))
                if len(batch) >= 100_000:
                    conn.executemany(insert_sql, batch)
                    conn.commit()
                    written += len(batch)
                    print(f"  escritos: {written:,}")
                    batch.clear()
        if batch:
            conn.executemany(insert_sql, batch)
            conn.commit()
            written += len(batch)
            batch.clear()

        print(f"TOTAL escritos: {written:,}")

        # 5) Índices para consultas posteriores
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_pares_repo1 ON pares_de_repos(id_repo_1);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_pares_repo2 ON pares_de_repos(id_repo_2);"
        )
        conn.commit()
        cur.close()
        conn.close()

        # 6) Resto de tu pipeline (forks/issues/contributors, etc.) puede reutilizar la tabla ya creada:
        print("UPDATE: count_forked desde forks")
        sql_execute(
            """
        WITH fp AS (
        SELECT f1.id_repo AS id_repo_1,
                f2.id_repo AS id_repo_2,
                COUNT(DISTINCT f1.id_user) AS c
        FROM forks f1
        JOIN forks f2 ON f1.id_user = f2.id_user AND f1.id_repo < f2.id_repo
        GROUP BY 1,2
        )
        UPDATE pares_de_repos
        SET count_forked = COALESCE((
        SELECT c FROM fp
        WHERE fp.id_repo_1 = pares_de_repos.id_repo_1
            AND fp.id_repo_2 = pares_de_repos.id_repo_2
        ), 0);
        """
        )

        print("UPDATE: count_issues")
        sql_execute(
            """
        WITH ip AS (
        SELECT i1.id_repo AS id_repo_1,
                i2.id_repo AS id_repo_2,
                COUNT(DISTINCT i1.id_user) AS c
        FROM issues i1
        JOIN issues i2 ON i1.id_user = i2.id_user AND i1.id_repo < i2.id_repo
        GROUP BY 1,2
        )
        UPDATE pares_de_repos
        SET count_issues = COALESCE((
        SELECT c FROM ip
        WHERE ip.id_repo_1 = pares_de_repos.id_repo_1
            AND ip.id_repo_2 = pares_de_repos.id_repo_2
        ), 0);
        """
        )

        print("UPDATE: count_contributors")
        sql_execute(
            """
        WITH cp AS (
        SELECT c1.id_repo AS id_repo_1,
                c2.id_repo AS id_repo_2,
                COUNT(DISTINCT c1.id_user) AS c
        FROM contributors c1
        JOIN contributors c2 ON c1.id_user = c2.id_user AND c1.id_repo < c2.id_repo
        GROUP BY 1,2
        )
        UPDATE pares_de_repos
        SET count_contributors = COALESCE((
        SELECT c FROM cp
        WHERE cp.id_repo_1 = pares_de_repos.id_repo_1
            AND cp.id_repo_2 = pares_de_repos.id_repo_2
        ), 0);
        """
        )

        print("OK: pares_de_repos generada en memoria y persistida")

        # ---------- lenguaje dominante ----------
        print("ALTER: repos.id_language_dominant")

        print("UPDATE: repos.id_language_dominant")
        sql_execute(
            """
            UPDATE repos
            SET id_language_dominant = (
                SELECT rl.id_language
                FROM repo_languages rl
                WHERE rl.id_repo = repos.id_repo
                ORDER BY rl.bytes DESC, rl.id_language ASC
                LIMIT 1
            );
        """
        )

        # ---------- split de topics una sola vez ----------
        print("AUX: aux_topic_split")
        sql_execute("DROP TABLE IF EXISTS aux_topic_split;")
        sql_execute(
            """
            CREATE TABLE aux_topic_split AS
            WITH RECURSIVE s(id_repo, str, topic) AS (
                SELECT id_repo, TRIM(COALESCE(topics,'') || ','), NULL
                FROM repos
                WHERE topics IS NOT NULL AND LENGTH(TRIM(topics)) > 0
            UNION ALL
                SELECT
                id_repo,
                CASE WHEN INSTR(str, ',') > 0 THEN SUBSTR(str, INSTR(str, ',') + 1) ELSE '' END,
                TRIM(CASE WHEN INSTR(str, ',') > 0 THEN SUBSTR(str, 1, INSTR(str, ',') - 1) ELSE str END)
                FROM s
                WHERE str <> ''
            )
            SELECT id_repo, LOWER(topic) AS name
            FROM s
            WHERE topic IS NOT NULL AND topic <> '';
        """
        )
        sql_execute(
            "CREATE INDEX IF NOT EXISTS idx_aux_topics_name ON aux_topic_split(name);"
        )
        sql_execute(
            "CREATE INDEX IF NOT EXISTS idx_aux_topics_repo ON aux_topic_split(id_repo);"
        )

        print("CREATE: topics y repo_topics")
        sql_execute(
            """
            CREATE TABLE IF NOT EXISTS topics (
                id_topic INTEGER PRIMARY KEY,
                name   TEXT NOT NULL UNIQUE
            );
        """
        )
        sql_execute(
            """
            CREATE TABLE IF NOT EXISTS repo_topics (
                id_repo INTEGER NOT NULL,
                id_topic  INTEGER NOT NULL,
                PRIMARY KEY (id_repo, id_topic)
            );
        """
        )
        sql_execute("CREATE INDEX IF NOT EXISTS idx_topics_name ON topics(name);")
        sql_execute(
            "CREATE INDEX IF NOT EXISTS idx_repo_topics_repo ON repo_topics(id_repo);"
        )

        print("UPSERT: topics")
        sql_execute(
            """
            INSERT INTO topics(name)
            SELECT DISTINCT name
            FROM aux_topic_split
            WHERE name <> ''
            ON CONFLICT(name) DO NOTHING;
        """
        )

        print("UPSERT: repo_topics")
        sql_execute(
            """
            INSERT OR IGNORE INTO repo_topics(id_repo, id_topic)
            SELECT ts.id_repo, t.id_topic
            FROM aux_topic_split ts
            JOIN topics t ON t.name = ts.name;
        """
        )

        # ---------- repos_vistos ----------
        print("CREATE: repos_vistos + índices")
        sql_execute(
            """
            CREATE TABLE IF NOT EXISTS repos_vistos (
                id_repo INTEGER NOT NULL,
                id_user INTEGER NOT NULL,
                PRIMARY KEY(id_repo, id_user)
            );
        """
        )
        sql_execute(
            "CREATE INDEX IF NOT EXISTS idx_repos_vistos_repo ON repos_vistos(id_repo);"
        )
        sql_execute(
            "CREATE INDEX IF NOT EXISTS idx_repos_vistos_user ON repos_vistos(id_user);"
        )

        # ---------- cleanup auxiliares ----------
        print("CLEANUP: auxiliares")
        sql_execute("DROP TABLE IF EXISTS aux_user_repos;")
        sql_execute("DROP TABLE IF EXISTS aux_forks_pairs;")
        sql_execute("DROP TABLE IF EXISTS aux_issues_pairs;")
        sql_execute("DROP TABLE IF EXISTS aux_contributors_pairs;")
        sql_execute("DROP TABLE IF EXISTS aux_topic_split;")

        print("DONE")
    print("TOP10: por repo")
    sql_execute("DROP TABLE IF EXISTS top10_por_repo;")
    sql_execute(
        """
    CREATE TABLE top10_por_repo AS
    WITH edges AS (
    SELECT id_repo_1 AS rep, id_repo_2 AS nbr, count_forked, count_stars FROM pares_de_repos
    UNION ALL
    SELECT id_repo_2 AS rep, id_repo_1 AS nbr, count_forked, count_stars FROM pares_de_repos
    ),
    scored AS (
    SELECT rep, nbr, count_forked, count_stars,
            SUM(CASE WHEN count_forked > 0 THEN 1 ELSE 0 END)
            OVER (PARTITION BY rep) AS rep_has_forks
    FROM edges
    ),
    ranked AS (
    SELECT rep, nbr, count_forked, count_stars, rep_has_forks,
            ROW_NUMBER() OVER (
            PARTITION BY rep
            ORDER BY
                CASE WHEN rep_has_forks > 0 THEN count_forked END DESC,
                count_stars DESC,
                nbr ASC
            ) AS rn
    FROM scored
    )
    SELECT rep, nbr, count_forked, count_stars
    FROM ranked
    WHERE rn <= 10;
    """
    )
    sql_execute("CREATE INDEX IF NOT EXISTS idx_top10_rep ON top10_por_repo(rep);")
    sql_execute("CREATE INDEX IF NOT EXISTS idx_top10_nbr ON top10_por_repo(nbr);")

    print("TOP10: tabla final no dirigida")
    sql_execute("DROP TABLE IF EXISTS pares_top10;")
    sql_execute(
        """
    CREATE TABLE pares_top10 AS
    SELECT
    CASE WHEN rep < nbr THEN rep ELSE nbr END AS id_repo_1,
    CASE WHEN rep < nbr THEN nbr ELSE rep END AS id_repo_2,
    MAX(count_forked) AS count_forked,
    MAX(count_stars)  AS count_stars
    FROM top10_por_repo
    GROUP BY 1,2;
    """
    )
    sql_execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_pares_top10 ON pares_top10(id_repo_1, id_repo_2);"
    )
    sql_execute(
        "CREATE INDEX IF NOT EXISTS idx_pares_top10_r1 ON pares_top10(id_repo_1);"
    )
    sql_execute(
        "CREATE INDEX IF NOT EXISTS idx_pares_top10_r2 ON pares_top10(id_repo_2);"
    )

    return


def recomendador_azar(id_user, repos_vistos, N=9):
    query = f"SELECT id_repo FROM repos WHERE id_repo NOT IN ({', '.join(['?']*len(repos_vistos))}) ORDER BY RANDOM() LIMIT ?;"
    repos = sql_select(query, repos_vistos + [N])
    return [r["id_repo"] for r in repos]


def recomendador_top_n(repos_desconocidos, N=9):
    """
    Devuelve los repositorios más populares (más estrellas) dentro de los repos_desconocidos.
    Mezcla info de lenguajes y topics para evitar devolver repos demasiado similares.

    La consulta:
      - Toma repos desconocidos
      - Les hace LEFT JOIN a languages y topics
      - Agrupa por repo
      - Ordena por stars DESC
      - Devuelve IDs únicos
    """

    if not repos_desconocidos:
        return []

    qmarks = ",".join("?" * len(repos_desconocidos))

    rows = sql_select(
        f"""
        SELECT r.id_repo
        FROM repos r
        LEFT JOIN repo_topics rt ON rt.id_repo = r.id_repo
        LEFT JOIN repo_languages rl ON rl.id_repo = r.id_repo
        WHERE r.id_repo IN ({qmarks})
        GROUP BY r.id_repo
        ORDER BY r.stars DESC,
         COUNT(DISTINCT rl.id_language) DESC,
         COUNT(DISTINCT rt.id_topic) DESC
        LIMIT ?;
        """,
        repos_desconocidos + [N],
    )

    return [r["id_repo"] for r in rows]


def recomendador_pares(id_user, repos_relevantes, repos_desconocidos, N=9):
    # TODO:
    # NOTE: Hecho
    query = f"""SELECT DISTINCT id_repo_2 AS id_repo
                       FROM pares_top10
                      WHERE id_repo_1 IN ({",".join("?"*len(repos_relevantes))})
                        AND id_repo_2 IN ({",".join("?"*len(repos_desconocidos))})
                      ORDER BY count_forked DESC
                      LIMIT ?;"""
    res = sql_select(
        query,
        repos_relevantes + repos_desconocidos + [N],
    )

    id_repos = [i["id_repo"] for i in res]
    return id_repos


def recomendador_expansion(
    repo_inicial: int,
    repos_desconocidos: list[int],
    N: int = 10,
    max_depth: int = 3,
):
    """
    A partir de un repo, buscar recomendaciones siguiendo pares_top10.
    Si no se llega a N en el primer nivel, expande: pares de los pares.
    BFS por niveles, evitando loops.

    - Se puede caminar por cualquier repo presente en pares_top10.
    - Solo se recomiendan repos que estén en repos_desconocidos.
    """

    # Para membership O(1)
    desconocidos_set = set(repos_desconocidos)

    recomendados: list[int] = []
    visitados = set([repo_inicial])  # nodos ya visitados en el grafo
    frontera = [repo_inicial]  # nivel actual

    depth = 0

    while frontera and len(recomendados) < N and depth < max_depth:
        proximos = []

        for repo in frontera:
            query = """
                SELECT id_repo_2 AS id_repo, count_forked
                FROM pares_top10
                WHERE id_repo_1 = ?
                ORDER BY count_forked DESC
            """
            rows = sql_select(query, [int(repo)])

            for r in rows:
                rid = r["id_repo"]

                # Evitar loops en el grafo
                if rid in visitados:
                    continue

                visitados.add(rid)
                proximos.append(rid)

                # Solo recomiendo si es desconocido para el usuario
                if rid in desconocidos_set and len(recomendados) < N:
                    recomendados.append(rid)

        frontera = proximos
        depth += 1

    return recomendados


def recomendador_perfiles(
    id_user,
    repos_relevantes,
    repos_desconocidos,
    N=9,
    MIN_topic_COUNT=1,
    ALPHA=0.6,
    BETA=0.4,
):
    """
    Scoring = ALPHA * afinidad_por_topics + BETA * afinidad_por_lenguajes.
    - Perfil de topics: frecuencia normalizada en repos_relevantes.
    - Perfil de lenguajes: proporción por bytes usando repo_languages.
    """

    if not repos_relevantes or not repos_desconocidos:
        return []

    qmarks_rel = ",".join("?" * len(repos_relevantes))
    qmarks_cand = ",".join("?" * len(repos_desconocidos))

    # --- Perfil topics del usuario (sobre repos_relevantes)
    rows = sql_select(
        f"""
        SELECT LOWER(t.name) AS topic, COUNT(*) AS c
        FROM repo_topics rt 
        JOIN topics t USING(id_topic)
        WHERE rt.id_repo IN ({qmarks_rel})
        GROUP BY 1
        HAVING COUNT(*) >= ?
        ORDER BY c DESC;
    """,
        repos_relevantes + [MIN_topic_COUNT],
    )
    total_topics = float(sum(r["c"] for r in rows)) or 1.0
    perfil_topics = {r["topic"]: r["c"] / total_topics for r in rows}

    # --- Perfil LENGUAJES por bytes (sobre repos_relevantes)
    rows = sql_select(
        f"""
        SELECT rl.id_language, SUM(rl.bytes) AS b
        FROM repo_languages rl
        WHERE rl.id_repo IN ({qmarks_rel})
        GROUP BY 1
        HAVING SUM(rl.bytes) > 0;
    """,
        repos_relevantes,
    )
    total_bytes = float(sum(r["b"] for r in rows)) or 1.0
    perfil_lang = {r["id_language"]: r["b"] / total_bytes for r in rows}

    # --- Candidatos: topics y lenguajes (obtenemos ambos)
    # topics por repo
    cand_topics = sql_select(
        f"""
        SELECT rt.id_repo, LOWER(t.name) AS topic
        FROM repo_topics rt 
        JOIN topics t USING(id_topic)
        WHERE rt.id_repo IN ({qmarks_cand});
    """,
        repos_desconocidos,
    )

    # Lenguajes por repo con proporción interna por bytes
    cand_lang = sql_select(
        f"""
        WITH repo_tot AS (
          SELECT id_repo, SUM(bytes) AS tot
          FROM repo_languages
          WHERE id_repo IN ({qmarks_cand})
          GROUP BY 1
        )
        SELECT rl.id_repo, rl.id_language,
               CASE WHEN rt.tot > 0 THEN 1.0 * rl.bytes / rt.tot ELSE 0 END AS p
        FROM repo_languages rl
        JOIN repo_tot rt USING(id_repo);
    """,
        repos_desconocidos,
    )

    # Indexamos

    topics_por_repo = defaultdict(list)
    for r in cand_topics:
        topics_por_repo[r["id_repo"]].append(r["topic"])

    langs_por_repo = defaultdict(list)
    for r in cand_lang:
        langs_por_repo[r["id_repo"]].append((r["id_language"], r["p"]))

    # --- Scoring
    scores = []
    for rid in repos_desconocidos:
        # afinidad por topics: suma de pesos del perfil para cada topic del candidato
        tscore = 0.0
        for tg in topics_por_repo.get(rid, []):
            tscore += perfil_topics.get(tg, 0.0)

        # afinidad por lenguajes: producto punto entre dist. del candidato y perfil del user
        lscore = 0.0
        for lid, p in langs_por_repo.get(rid, []):
            lscore += p * perfil_lang.get(lid, 0.0)

        score = ALPHA * tscore + BETA * lscore
        scores.append((rid, score))

    scores.sort(key=lambda x: x[1], reverse=True)
    return [rid for rid, _ in scores[:N]]


###


def recomendar(id_user, repos_relevantes=None, repos_desconocidos=None, N=9):
    if not repos_relevantes:
        repos_relevantes = repos_valorados(id_user)

    if not repos_desconocidos:
        repos_desconocidos = repos_no_interactuados(id_user, repos_relevantes)

    # rec = recomendador_azar(id_user, repos_relevantes, N)
    if len(repos_relevantes) <= 20:
        rec = recomendador_top_n(repos_desconocidos, N)
    elif len(repos_relevantes) <= 40:
        rec = recomendador_pares(id_user, repos_relevantes, repos_desconocidos, N)
    else:
        rec = recomendador_perfiles(id_user, repos_relevantes, repos_desconocidos, N)

    return rec


from typing import Dict, List


def recomendar_mix(
    id_user: int,
    repos_relevantes: List[int] | None = None,
    repos_desconocidos: List[int] | None = None,
    N_por_seccion: Dict[str, int] | None = None,
) -> Dict[str, List[int]]:
    """
    Devuelve un dict {seccion: [id_repo, ...]} mezclando varios algoritmos.

    Secciones:
      - "perfiles": recomendador_perfiles (muy personalizado).
      - "pares": recomendador_pares (colaborativo / similar users/items).
      - "top": recomendador_top_n (repos muy populares / globales).

    La distribución entre secciones se ajusta según la cantidad de repos
    relevantes que tiene el usuario (cantidad de interacciones).
    """

    if not repos_relevantes:
        repos_relevantes = repos_valorados(id_user)
    r_vistos = repos_vistos(id_user)
    if not repos_desconocidos:
        repos_desconocidos = repos_no_interactuados(id_user, r_vistos)

    cant_rel = len(repos_relevantes)

    # Si no viene N_por_seccion, definimos uno dinámico
    if N_por_seccion is None:
        N_total = 12  # total de repos recomendados que querés mostrar en la vista

        if cant_rel < 10:
            # Pocas interacciones: confiamos casi solo en popularidad global
            N_por_seccion = {
                "perfiles": 0,
                "pares": 0,
                "top": N_total,
            }
        elif cant_rel < 20:
            # Intermedio: algo de personalización, pero todavía bastante "top"
            n_perfiles = int(N_total * 0.3)
            n_pares = int(N_total * 0.3)
            n_top = N_total - n_perfiles - n_pares
            N_por_seccion = {
                "perfiles": n_perfiles,
                "pares": n_pares,
                "top": n_top,
            }
        else:
            # Muchas interacciones: metemos fuerte perfiles/pares
            n_perfiles = int(N_total * 0.4)
            n_pares = int(N_total * 0.4)
            n_top = N_total - n_perfiles - n_pares
            N_por_seccion = {
                "perfiles": n_perfiles,
                "pares": n_pares,
                "top": n_top,
            }

    # ---- calcular cada sección según N_por_seccion ----
    n_perfil = N_por_seccion.get("perfiles", 0)
    ids_perfiles = (
        recomendador_perfiles(id_user, repos_relevantes, repos_desconocidos, n_perfil)
        if n_perfil > 0
        else []
    )

    n_pares = N_por_seccion.get("pares", 0)
    ids_pares = (
        recomendador_pares(id_user, repos_relevantes, repos_desconocidos, n_pares)
        if n_pares > 0
        else []
    )

    n_top = N_por_seccion.get("top", 0)
    ids_top = recomendador_top_n(repos_desconocidos, n_top) if n_top > 0 else []

    # ---- deduplicar manteniendo prioridad por sección ----
    def dedup(seq, ya_usados):
        out = []
        usados = set(ya_usados)
        for x in seq:
            if x not in usados:
                usados.add(x)
                out.append(x)
        return out

    # Prioridad: perfiles > pares > top
    ids_perfiles = dedup(ids_perfiles, set())
    ids_pares = dedup(ids_pares, set(ids_perfiles))
    ids_top = dedup(ids_top, set(ids_perfiles) | set(ids_pares))

    return {
        "perfiles": ids_perfiles,
        "pares": ids_pares,
        "top": ids_top,
    }


def armar_tabla_ratings():
    # Pesos (dejalo acá así es fácil cambiarlos)
    w_star = 1.0
    w_fork = 2.0
    w_issue = 2.0
    w_contrib = 3.0

    print("Armando tabla user_repo_ratings")

    # 1) Borrar tabla previa (si existe) para recrear con el nuevo esquema
    sql_execute("DROP TABLE IF EXISTS user_repo_ratings;")

    # 2) Crear tabla con desglose de interacciones + score
    sql_execute(
        """
        CREATE TABLE IF NOT EXISTS user_repo_ratings (
            id_user        INTEGER,
            id_repo        INTEGER,
            has_star       INTEGER DEFAULT 0,  -- 0/1
            n_stars        INTEGER DEFAULT 0,  -- cantidad de stars (normalmente 1)
            n_forks        INTEGER DEFAULT 0,
            n_issues       INTEGER DEFAULT 0,
            total_commits  INTEGER DEFAULT 0,
            raw_score      REAL,              -- score con los pesos
            PRIMARY KEY (id_user, id_repo)
        );
        """
    )

    # 3) Insertar nuevos ratings
    sql_execute(
        f"""
        WITH
        all_pairs AS (
            SELECT id_user, id_repo FROM stargazers
            UNION
            SELECT id_user, id_repo FROM forks
            UNION
            SELECT id_user, id_repo FROM issues
            UNION
            SELECT id_user, id_repo FROM contributors
        ),
        stars AS (
            SELECT id_user, id_repo, COUNT(*) AS n_stars
            FROM stargazers
            GROUP BY id_user, id_repo
        ),
        forks_agg AS (
            SELECT id_user, id_repo, COUNT(*) AS n_forks
            FROM forks
            GROUP BY id_user, id_repo
        ),
        issues_agg AS (
            SELECT id_user, id_repo, COUNT(*) AS n_issues
            FROM issues
            GROUP BY id_user, id_repo
        ),
        contribs AS (
            SELECT id_user, id_repo, SUM(commits) AS total_commits
            FROM contributors
            GROUP BY id_user, id_repo
        )
        INSERT INTO user_repo_ratings (
            id_user,
            id_repo,
            has_star,
            n_stars,
            n_forks,
            n_issues,
            total_commits,
            raw_score
        )
        SELECT
            p.id_user,
            p.id_repo,
            CASE WHEN COALESCE(s.n_stars, 0) > 0 THEN 1 ELSE 0 END AS has_star,
            COALESCE(s.n_stars, 0)        AS n_stars,
            COALESCE(f.n_forks, 0)        AS n_forks,
            COALESCE(i.n_issues, 0)       AS n_issues,
            COALESCE(c.total_commits, 0)  AS total_commits,
            -- raw_score con los pesos definidos arriba
            ({w_star} * COALESCE(s.n_stars, 0))
          + ({w_fork} * COALESCE(f.n_forks, 0))
          + ({w_issue} * COALESCE(i.n_issues, 0))
          + ({w_contrib} * log(1 + COALESCE(c.total_commits, 0))) AS raw_score
        FROM all_pairs p
        LEFT JOIN stars     s ON p.id_user = s.id_user AND p.id_repo = s.id_repo
        LEFT JOIN forks_agg f ON p.id_user = f.id_user AND p.id_repo = f.id_repo
        LEFT JOIN issues_agg i ON p.id_user = i.id_user AND p.id_repo = i.id_repo
        LEFT JOIN contribs  c ON p.id_user = c.id_user AND p.id_repo = c.id_repo
        ;
        """
    )


def entrenar_surprise(path_surprise="surprise_model_base.pkl"):
    from surprise import Dataset, Reader, SVD, prediction_algorithms
    from surprise.model_selection import cross_validate, train_test_split
    import pandas as pd

    reader = Reader(rating_scale=(1, 10))
    rows = sql_select("SELECT id_user, id_repo, raw_score_int FROM user_repo_ratings;")

    df = pd.DataFrame(rows, columns=["user", "item", "raw_score_int"])
    data = Dataset.load_from_df(df[["user", "item", "raw_score_int"]], reader)
    del rows
    del df
    algo = prediction_algorithms.baseline_only.BaselineOnly(verbose=True)

    cross_validate(algo, data, measures=["RMSE", "MAE"], cv=3, verbose=True)

    # Entrenar en todo el dataset
    trainset = data.build_full_trainset()
    # algo = SVD()

    algo.fit(trainset)

    # Predecir rating user–repo
    uid = 43809577  # id_user
    iid = 17371412  # id_repo
    pred = algo.predict(uid, iid)

    print(pred.est)
    # guardar modelo + trainset
    bundle = {"algo": algo, "trainset": trainset}

    with open(path_surprise, "wb") as f:
        pickle.dump(bundle, f)


import numpy as np


def recomendador_als(
    id_user,
    repos_relevantes,  # no lo usamos, pero mantengo firma
    repos_candidatos,  # acá viene "candidatos_test"
    N,
    als_model,
    user_item,
    user_to_idx,
    repo_to_idx,
):
    # Si el user no existe en el modelo, devolvés algo sencillo (por ejemplo top-n global)
    if id_user not in user_to_idx:
        # fallback: por ejemplo usar recomendador_top_n sobre repos_candidatos
        print("Sin usuario")
        return recomendador_top_n(repos_candidatos, N)

    uidx = user_to_idx[id_user]
    print(f"{id_user}, {uidx}")

    # Filtrar candidatos que existan en el modelo
    candidatos_idx = [repo_to_idx[r] for r in repos_candidatos if r in repo_to_idx]
    if not candidatos_idx:
        # Si no hay candidatos conocidos por el modelo, devolvés vacío o top_n global
        print("sin candidatos")
        return []

    candidatos_idx = np.array(candidatos_idx, dtype=np.int64)

    # Pedir ranking SOLO sobre esos items
    item_indices, scores = als_model.recommend(
        userid=uidx,
        user_items=user_item,
        N=min(N, len(candidatos_idx)),
        items=candidatos_idx,
        filter_already_liked_items=False,  # ya estás controlando los candidatos vos
    )
    # Invertir mapping índice -> id_repo
    idx_to_repo = {v: k for k, v in repo_to_idx.items()}

    # Ordenar por score ya viene ordenado de mayor a menor
    rec_repos = [idx_to_repo[i] for i in item_indices]
    return rec_repos


import numpy as np


def recomendador_surprise_svd_fast(
    id_user,
    repos_relevantes,  # no se usa, se mantiene por compatibilidad
    repos_candidatos,  # lista de id_repo candidatos (raw IDs)
    N,
    svd_model,  # modelo Surprise SVD ya entrenado
):
    """
    Versión rápida usando factores latentes de SVD.
    Calcula los scores para todos los candidatos en un solo producto matricial.
    """

    if not repos_candidatos:
        return []

    trainset = svd_model.trainset

    # 1) Si el usuario no está en el trainset → fallback sencillo
    try:
        uid_inner = trainset.to_inner_uid(str(id_user))
    except ValueError:
        # fallback: por ejemplo, devolver los más populares entre candidatos
        # o simplemente los primeros N
        return repos_candidatos[:N]

    # 2) Convertir candidatos raw_id → inner_id (solo los conocidos por el modelo)
    candidatos_inner = []
    candidatos_raw_filtrados = []
    for rid in repos_candidatos:
        try:
            iid_inner = trainset.to_inner_iid(str(rid))
        except ValueError:
            continue  # item no visto en el entrenamiento
        candidatos_inner.append(iid_inner)
        candidatos_raw_filtrados.append(rid)

    if not candidatos_inner:
        return []

    candidatos_inner = np.array(candidatos_inner, dtype=np.int64)

    # 3) Obtener factores latentes
    # pu: matriz (n_users, k)  ; qi: (n_items, k)
    pu = svd_model.pu[uid_inner]  # shape (k,)
    qi = svd_model.qi[candidatos_inner, :]  # shape (num_cand, k)

    # 4) Score = producto punto entre pu y cada fila de qi
    #    → vector de scores de tamaño num_cand
    scores = qi @ pu  # (num_cand,)

    # 5) Elegir el top-N sin ordenar todo el vector (más eficiente)
    N = min(N, len(scores))
    # índices de los N mayores (no ordenados)
    top_idx = np.argpartition(scores, -N)[-N:]
    # ordenarlos por score descendente
    top_idx = top_idx[np.argsort(scores[top_idx])[::-1]]

    # 6) Mapear de vuelta a raw ids
    rec_repos = [candidatos_raw_filtrados[i] for i in top_idx]
    return rec_repos


def recomendador_nn(
    id_user,
    repos_relevantes_training,  # lista de id_repo (train del fold)
    repos_candidatos,  # lista de id_repo candidatos
    N,
    pack,  # dict devuelto por load_recommender_nn
):
    """
    Devuelve lista de id_repo recomendados (top-N) sin data leakage.
    """
    model = pack["model"]
    repo_content_matrix = pack["repo_content_matrix"]
    emb_dim = pack["emb_dim"]
    lang_cols = pack["lang_cols"]
    user_id_to_idx = pack["user_id_to_idx"]
    repo_id_to_idx = pack["repo_id_to_idx"]
    rating_mean = pack["rating_mean"]
    rating_std = pack["rating_std"]
    repos_features = pack["repos_features"]
    df_ratings = pack["df_ratings"]

    user_key = str(id_user)
    if user_key not in user_id_to_idx:
        # fallback simple: devolver primeros N candidatos
        return repos_candidatos[:N]

    uidx = user_id_to_idx[user_key]

    # 1) construir perfil dinámico del usuario con SOLO repos_relevantes_training
    user_profile_vec = build_user_profile_from_training(
        id_user=id_user,
        repos_relevantes_training=repos_relevantes_training,
        df_ratings=df_ratings,
        repo_content_matrix=repo_content_matrix,
        repo_id_to_idx=repo_id_to_idx,
        emb_dim=emb_dim,
    )

    # 2) features de candidatos
    cand_df = pd.DataFrame({"id_repo": repos_candidatos})
    cand_df = cand_df.merge(
        repos_features[["id_repo", "repo_idx"] + lang_cols],
        on="id_repo",
        how="inner",
    )
    if cand_df.empty:
        return []

    repo_idx_arr = cand_df["repo_idx"].values.astype("int32")
    lang_arr = cand_df[lang_cols].values.astype("float32")

    num_cand = len(cand_df)
    user_idx_arr = np.full((num_cand,), uidx, dtype="int32")
    user_profile_arr = np.repeat(user_profile_vec[None, :], num_cand, axis=0)

    # 3) predicción
    pred_norm = model.predict(
        {
            "user_input": user_idx_arr,
            "repo_input": repo_idx_arr,
            "lang_input": lang_arr,
            "user_profile_input": user_profile_arr,
        },
        batch_size=2048,
        verbose=0,
    ).reshape(-1)

    pred = pred_norm * rating_std + rating_mean
    cand_df["score"] = pred

    cand_df = cand_df.sort_values("score", ascending=False)
    top = cand_df["id_repo"].head(N).tolist()
    return top


def recomendar_test(
    id_user,
    repos_relevantes=None,
    repos_desconocidos=None,
    N=9,
    recomendador="top",
    args={},
):
    if not repos_relevantes:
        repos_relevantes = repos_valorados(id_user)

    if not repos_desconocidos:
        repos_desconocidos = repos_no_interactuados(id_user, repos_relevantes)
    if recomendador == "azar":
        rec = recomendador_azar(id_user, repos_relevantes, N)
    elif recomendador == "top":
        rec = recomendador_top_n(repos_desconocidos, N)
    elif recomendador == "pares":
        rec = recomendador_pares(id_user, repos_relevantes, repos_desconocidos, N)
    elif recomendador == "perfiles":
        rec = recomendador_perfiles(
            id_user,
            repos_relevantes,
            repos_desconocidos,
            ALPHA=args.get("alpha", 0.9),
            BETA=args.get("beta", 0.1),
        )

    elif recomendador == "als":
        rec = recomendador_als(
            id_user,
            repos_relevantes,
            repos_desconocidos,
            N,
            als_model=args["als_model"],
            user_item=args["user_item"],
            user_to_idx=args["user_to_idx"],
            repo_to_idx=args["repo_to_idx"],
        )
    elif recomendador == "suprise":
        rec = recomendador_surprise_svd_fast(
            id_user,
            repos_relevantes,
            repos_desconocidos,
            N,
            surprise_model=args["model"],
        )
    elif recomendador == "embeddings":
        rec = recomendador_nn(id_user, repos_relevantes, repos_desconocidos, N, args)

    return rec


def recomendar_contexto(id_user, id_repo, N=3):
    repos_relevantes = repos_interactuados(id_user)
    repos_desconocidos = repos_no_interactuados(id_user, repos_relevantes)

    # return recomendador_azar(id_user, repos_relevantes, repos_desconocidos, N)
    return recomendador_expansion(id_repo, repos_desconocidos, N)


###


import time


def cross_validate_recommender(
    id_user,
    n_splits=5,
    shuffle=True,
    random_state=42,
    top_k=20,
    recomendador="top",
    args={},
):
    repos_relevantes = np.array(repos_valorados(id_user))
    repos_desconocidos = repos_no_interactuados(id_user, repos_relevantes.tolist())

    kf = KFold(
        n_splits=n_splits,
        shuffle=shuffle,
        random_state=random_state,
    )

    scores = []

    for fold, (train_idx, test_idx) in enumerate(kf.split(repos_relevantes), start=1):
        t0 = time.perf_counter()

        repos_relevantes_training = repos_relevantes[train_idx].tolist()
        repos_relevantes_testing = repos_relevantes[test_idx].tolist()

        candidatos_test = repos_relevantes_testing + repos_desconocidos

        recomendacion = recomendar_test(
            id_user,
            repos_relevantes_training,
            candidatos_test,
            top_k,
            recomendador,
            args,
        )

        relevance_scores = relevancia_repos_interactuados(id_user, recomendacion)
        score = metricas.normalized_discounted_cumulative_gain(relevance_scores)
        scores.append(score)

        t1 = time.perf_counter()

    mean_score = float(np.mean(scores))
    std_score = float(np.std(scores))
    return mean_score, std_score, scores


def run_cv(id_user, recomendador, a={}):
    try:
        _, _, scores_folds = cross_validate_recommender(
            id_user, recomendador=recomendador, args=a
        )
    except Exception as e:
        print(f"error {e}")

    return scores_folds


import pandas as pd


import sqlite3
import numpy as np
import pandas as pd
from scipy.sparse import coo_matrix, save_npz, load_npz


def cargar_interacciones():
    conn = sqlite3.connect(DATABASE_FILE)

    df = pd.read_sql_query(
        """
        SELECT id_user, id_repo, raw_score
        FROM user_repo_ratings
        WHERE raw_score > 0;
        """,
        conn,
    )
    conn.close()

    if df.empty:
        raise ValueError(
            "user_repo_ratings está vacío; corré armar_tabla_ratings primero."
        )

    # Índices consecutivos
    user_ids = df["id_user"].unique()
    repo_ids = df["id_repo"].unique()

    user_to_idx = {u: i for i, u in enumerate(user_ids)}
    repo_to_idx = {r: i for i, r in enumerate(repo_ids)}

    df["u_idx"] = df["id_user"].map(user_to_idx)
    df["i_idx"] = df["id_repo"].map(repo_to_idx)

    # Matriz user x item
    user_item = coo_matrix(
        (
            df["raw_score"].astype(np.float32),
            (df["u_idx"], df["i_idx"]),
        ),
        shape=(len(user_ids), len(repo_ids)),
    ).tocsr()

    return df, user_item, user_to_idx, repo_to_idx


import pickle
from implicit.als import AlternatingLeastSquares
import os

os.environ["OPENBLAS_NUM_THREADS"] = "1"  # evita conflicto de threads con ALS

ALS_MODEL_PATH = "als/als_model.pkl"
ALS_MATRIX_PATH = "als/user_item.npz"


def matriz_stats(user_item):
    users, items = user_item.shape
    nnz = user_item.nnz
    total = users * items
    densidad = nnz / total if total > 0 else 0

    print(f"Usuarios: {users}")
    print(f"Repos: {items}")
    print(f"Interacciones (non-zero): {nnz}")
    print(f"Densidad: {densidad*100:.6f}%")


def entrenar_y_guardar_als(
    num_factors=64,
    reg=0.1,
    iters=20,
    num_threads=8,
    model_path=ALS_MODEL_PATH,
    matrix_path=ALS_MATRIX_PATH,
):
    print("Cargando interacciones...")
    df, user_item, user_to_idx, repo_to_idx = cargar_interacciones()
    matriz_stats(user_item)

    # implicit espera item_users (items x users)
    item_user = user_item.T.tocsr()

    print("Entrenando ALS...")
    model = AlternatingLeastSquares(
        factors=num_factors,
        regularization=reg,
        iterations=iters,
        num_threads=num_threads,
        use_native=True,
        calculate_training_loss=True,  # activa cálculo de loss interno
    )
    model.fit(item_user)

    print(f"Guardando modelo en {model_path}...")
    bundle = {
        "model": model,
        "user_to_idx": user_to_idx,
        "repo_to_idx": repo_to_idx,
    }
    with open(model_path, "wb") as f:
        pickle.dump(bundle, f)

    print(f"Guardando matriz user_item en {matrix_path}...")
    save_npz(matrix_path, user_item)

    print("Listo.")
    return model, user_item, user_to_idx, repo_to_idx


def cargar_surprise(path_model="surprise_model.pkl"):
    with open(path_model, "rb") as f:
        bundle = pickle.load(f)

    algo = bundle["algo"]
    trainset = bundle["trainset"]

    return algo, trainset


def cargar_modelo_y_matriz(
    model_path=ALS_MODEL_PATH,
    matrix_path=ALS_MATRIX_PATH,
):
    with open(model_path, "rb") as f:
        bundle = pickle.load(f)

    model = bundle["model"]
    model.num_threads = 1

    user_to_idx = bundle["user_to_idx"]
    repo_to_idx = bundle["repo_to_idx"]

    user_item = load_npz(matrix_path)

    return model, user_item, user_to_idx, repo_to_idx


def recomendar_para_usuario(model, user_item, user_to_idx, repo_to_idx, id_user, N=20):
    if id_user not in user_to_idx:
        raise ValueError(f"Usuario {id_user} no está en user_repo_ratings")

    uidx = user_to_idx[id_user]

    # recommended → (indices_items, scores)
    item_indices, scores = model.recommend(
        userid=uidx,
        user_items=user_item,
        N=N,
        filter_already_liked_items=True,  # no recomendar lo ya visto
    )

    idx_to_repo = {v: k for k, v in repo_to_idx.items()}

    recomendaciones = [
        {"id_repo": idx_to_repo[i], "score": float(s)}
        for i, s in zip(item_indices, scores)
    ]
    return recomendaciones


def als_entrenar_y_probar():
    # 1) Entrenar y guardar
    model, user_item, user_to_idx, repo_to_idx = entrenar_y_guardar_als(
        num_factors=64,
        reg=0.1,
        iters=20,
        num_threads=8,
    )

    # 2) Elegir un usuario de prueba (por ejemplo el primero de la tabla)
    ejemplo_id_user = next(iter(user_to_idx.keys()))

    print(f"Probando recomendaciones para usuario {ejemplo_id_user}...")
    recos = recomendar_para_usuario(
        model,
        user_item,
        user_to_idx,
        repo_to_idx,
        id_user=ejemplo_id_user,
        N=10,
    )

    for r in recos:
        print(f"id_repo={r['id_repo']}  score={r['score']:.3f}")


def test_recomendaciones(recomendadores, args={}):
    print("cargando usarios")
    # id_users = sql_select(
    #    "SELECT id_user FROM users WHERE (SELECT count(*) FROM contributors WHERE id_user = users.id_user) >= 10 limit 100;"
    # )
    id_users = sql_select(
        "SELECT id_user FROM user_repo_ratings GROUP BY id_user HAVING COUNT(*) > 200 limit 200;"
    )
    id_users = [i["id_user"] for i in id_users]
    # args = [{"alpha": x, "beta": 1 - x} for x in [0.595, 0.6, 0.605]]
    resultados = {}
    for r in recomendadores:
        all_folds = []
        l = len(id_users)
        with ProcessPoolExecutor(max_workers=7) as ex:
            futures = [ex.submit(run_cv, id_user, r, args) for id_user in id_users]
            for i, fut in enumerate(as_completed(futures)):
                print(f"usuario {i}/{l}")
                scores_folds = fut.result()
                all_folds.extend(scores_folds)
            print(all_folds)
        resultados[r] = sum(all_folds) / len(all_folds)
    print(resultados)
    return resultados


def test_recomendaciones_secuencial(recomendadores, args):
    id_users = sql_select(
        "SELECT id_user FROM user_repo_ratings GROUP BY id_user HAVING COUNT(*) > 200 limit 200;"
    )
    id_users = [i["id_user"] for i in id_users]

    resultados = {}

    for r in recomendadores:
        all_folds = []
        print(f"evaluando recomendador: {r}")
        for i, id_user in enumerate(id_users):
            print(f"  user {i+1}/{len(id_users)}")
            try:
                _, _, scores_folds = cross_validate_recommender(
                    id_user, recomendador=r, args=args
                )
                all_folds.extend(scores_folds)
            except Exception as e:
                print(f"error: {e}")

        resultados[r] = sum(all_folds) / len(all_folds)
    print(resultados)


import os
import json
import numpy as np
import pandas as pd

ARTIFACT_DIR = "recommender_artifacts"


def build_user_profile_from_training(
    id_user,
    repos_relevantes_training,  # lista de id_repo (train del fold)
    df_ratings,  # DataFrame con columnas: id_user, id_repo, rating
    repo_content_matrix,
    repo_id_to_idx,
    emb_dim,
):
    # Filtrar filas de ese user y esos repos
    sub = df_ratings[
        (df_ratings["id_user"] == id_user)
        & (df_ratings["id_repo"].isin(repos_relevantes_training))
    ][["id_repo", "rating"]].copy()

    if sub.empty:
        return np.zeros((emb_dim,), dtype="float32")

    # Pesos a partir del rating (normalización local)
    r_min = sub["rating"].min()
    r_max = sub["rating"].max()
    if r_max == r_min:
        sub["rating_weight"] = 1.0
    else:
        sub["rating_weight"] = (sub["rating"] - r_min) / (r_max - r_min)

    repo_idx_arr = []
    w_list = []
    for _, row in sub.iterrows():
        rid = row["id_repo"]
        if str(rid) in repo_id_to_idx:
            repo_idx_arr.append(repo_id_to_idx[str(rid)])
            w_list.append(row["rating_weight"])

    if not repo_idx_arr:
        return np.zeros((emb_dim,), dtype="float32")

    repo_idx_arr = np.array(repo_idx_arr, dtype="int64")
    w = np.array(w_list, dtype="float32")

    repo_embs = repo_content_matrix[repo_idx_arr]
    w_sum = w.sum()
    if w_sum > 0:
        profile = (repo_embs * w[:, None]).sum(axis=0) / w_sum
    else:
        profile = repo_embs.mean(axis=0)

    return profile.astype("float32")


def load_recommender_nn(artifact_dir: str = ARTIFACT_DIR):
    # Modelo
    import tensorflow as tf

    model = tf.keras.models.load_model(os.path.join(artifact_dir, "model.keras"))

    # Embeddings de repos
    repo_content_matrix = np.load(os.path.join(artifact_dir, "repo_content_matrix.npy"))
    emb_dim = repo_content_matrix.shape[1]

    # Columnas de lenguajes
    with open(os.path.join(artifact_dir, "lang_cols.json")) as f:
        lang_cols = json.load(f)

    # Mapas ids → idx
    with open(os.path.join(artifact_dir, "user_id_to_idx.json")) as f:
        user_id_to_idx = json.load(f)
    with open(os.path.join(artifact_dir, "repo_id_to_idx.json")) as f:
        repo_id_to_idx = json.load(f)

    # Normalización rating
    with open(os.path.join(artifact_dir, "rating_norm.json")) as f:
        rating_meta = json.load(f)
    rating_mean = rating_meta["rating_mean"]
    rating_std = rating_meta["rating_std"]

    # repos_features
    repos_features = pd.read_csv(os.path.join(artifact_dir, "repos_features.csv"))

    # df_ratings: para construir perfil de usuario por fold
    df_ratings = pd.read_csv(os.path.join(artifact_dir, "df_ratings.csv"))

    return {
        "model": model,
        "repo_content_matrix": repo_content_matrix,
        "emb_dim": emb_dim,
        "lang_cols": lang_cols,
        "user_id_to_idx": user_id_to_idx,
        "repo_id_to_idx": repo_id_to_idx,
        "rating_mean": rating_mean,
        "rating_std": rating_std,
        "repos_features": repos_features,
        "df_ratings": df_ratings,
    }


if __name__ == "__main__":

    def test(id_user):
        repos_relevantes = repos_interactuados(id_user)
        # repos_desconocidos = repos_vistos(id_user) + repos_no_vistos(id_user)
        repos_desconocidos = repos_no_interactuados(id_user, repos_relevantes)
        random.shuffle(repos_relevantes)

        corte = int(len(repos_relevantes) * 0.8)
        repos_relevantes_training = repos_relevantes[:corte]
        repos_relevantes_testing = repos_relevantes[corte:] + repos_desconocidos

        recomendacion = recomendar(
            id_user, repos_relevantes_training, repos_relevantes_testing, 20
        )

        relevance_scores = relevancia_repos_interactuados(id_user, recomendacion)

        score = metricas.normalized_discounted_cumulative_gain(relevance_scores)
        return score

    ###

    fn = sys.argv[1]  # nombre de la función
    if fn is None:
        pass
    elif fn == "armar_tabla_ratings":
        armar_tabla_ratings()
    elif fn == "test_recomendaciones":
        test_recomendaciones()
    elif fn == "entrenar_surprise":
        entrenar_surprise()
    elif fn == "entrenar_als":
        entrenar_y_guardar_als(iters=100)
    elif fn == "test_perfiles":
        alphas = [0.6, 0.9]
        resultados = {}
        for a in alphas:
            print(f"perfiles_{a}")
            args = {"alpha": a, "beta": 1 - a}
            res = test_recomendaciones(recomendadores=["perfiles"], args=args)
            resultados[f"perfiles_{a}"] = res["perfiles"]
            print(resultados)

    elif fn == "azar":
        test_recomendaciones(recomendadores=["azar"])
    elif fn == "test_embeddings":
        args = load_recommender_nn()
        test_recomendaciones_secuencial(recomendadores=["embeddings"], args=args)

    elif fn == "test_surprise":
        algo, trainset = cargar_surprise("surprise_model_base.pkl")
        print("Modelo cargado")
        args = {
            "model": algo,
        }
        test_recomendaciones(recomendadores=["surprise"], args=args)

    elif fn == "test_als":
        print("cargndo modelo")
        model, user_item, user_to_idx, repo_to_idx = cargar_modelo_y_matriz()
        print("Modelo cargado")
        args = {
            "als_model": model,
            "user_item": user_item,
            "user_to_idx": user_to_idx,
            "repo_to_idx": repo_to_idx,
        }

        test_recomendaciones_secuencial(recomendadores=["als"], args=args)
    else:
        test_recomendaciones(recomendadores=[fn], args={})


"""
azar: NDCG global: 0.024801
top n: NDCG global: 0.041303
top n mix: 0.07454159763000119
pares: NDCG global: 0.090835
perfiles: NDCG global: 0.119593

{'perfiles_0.1': 0.07226180057045234, 
'perfiles_0.3': 0.08863274468605145, 
'perfiles_0.5': 0.09793076066214065, 
'perfiles_0.7': 0.10555087087191754, 
'perfiles_0.9': 0.09616124578259996}


{'perfiles_0.57': 0.10304175212081822, 
'perfiles_0.59': 0.10243453917876613, 
'perfiles_0.61': 0.10166145716187641, 
'perfiles_0.63': 0.10243307224779322}

{'perfiles_0.595': 0.10183993986040979, 
'perfiles_0.600': 0.10144837835767335, 
'perfiles_0.605': 0.10141299451529588}

{'perfiles_0.4': 0.12007776988402379, 'perfiles_0.5': 0.12555407701337754, 'perfiles_0.6': 0.13021445770321405, 'perfiles_0.7': 0.13669985237524612, 'perfiles_0.8': 0.14404748364508885}

perfiles: 0.09177359278055562
acv: 0.060917250372944966

para 200:
{'embeddings': 0.08237739798366873}
{'als': 0.08865903947501001}
{'perfiles': 0.13021445770321408}
"""
