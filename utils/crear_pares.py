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
