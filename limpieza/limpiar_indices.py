#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import sqlite3
from pathlib import Path

# Ruta a tu base de datos
DB_PATH = Path("datos/state.db")  # cámbiala si es necesario


def migrate(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()

    # Deshabilitar foreign keys durante la migración
    cur.execute("PRAGMA foreign_keys = OFF;")

    try:
        conn.execute("BEGIN;")

        # ==========================
        # 1) issues
        # ==========================
        # Original:
        # CREATE TABLE issues (
        #     id_repo INTEGER,
        #     id_user INTEGER,
        #     timestamp INTEGER,
        #     PRIMARY KEY (id_repo, id_user, timestamp)
        # );
        #
        # Nueva PK: (id_user, id_repo, timestamp)

        cur.execute(
            """
            CREATE TABLE issues_new (
                id_repo   INTEGER,
                id_user   INTEGER,
                timestamp INTEGER,
                PRIMARY KEY (id_user, id_repo, timestamp)
            );
            """
        )

        cur.execute(
            """
            INSERT INTO issues_new (id_repo, id_user, timestamp)
            SELECT id_repo, id_user, timestamp
            FROM issues;
            """
        )

        cur.execute("DROP TABLE issues;")
        cur.execute("ALTER TABLE issues_new RENAME TO issues;")

        # ==========================
        # 2) contributors
        # ==========================
        # Original:
        # CREATE TABLE contributors (
        #     id_repo INTEGER,
        #     id_user INTEGER,
        #     commits INTEGER,
        #     PRIMARY KEY (id_repo, id_user)
        # );
        #
        # Nueva PK: (id_user, id_repo)

        cur.execute(
            """
            CREATE TABLE contributors_new (
                id_repo  INTEGER,
                id_user  INTEGER,
                commits  INTEGER,
                PRIMARY KEY (id_user, id_repo)
            );
            """
        )

        cur.execute(
            """
            INSERT INTO contributors_new (id_repo, id_user, commits)
            SELECT id_repo, id_user, commits
            FROM contributors;
            """
        )

        cur.execute("DROP TABLE contributors;")
        cur.execute("ALTER TABLE contributors_new RENAME TO contributors;")

        cur.execute(
            """
            CREATE TABLE forks_new (
                id_repo INTEGER NOT NULL,
                id_user INTEGER NOT NULL,
                id_fork INTEGER NOT NULL,
                PRIMARY KEY (id_user, id_repo, id_fork)
            );
            """
        )

        cur.execute(
            """
            INSERT INTO forks_new (id_repo, id_user, id_fork)
            SELECT id_repo, id_user, id_fork
            FROM forks;
            """
        )

        # Dropear tabla vieja (se llevan todos sus índices asociados)
        cur.execute("DROP TABLE forks;")
        cur.execute("ALTER TABLE forks_new RENAME TO forks;")

        conn.commit()
        print("Migración completada correctamente.")

    except Exception as e:
        conn.rollback()
        print("Error durante la migración, se hizo ROLLBACK:")
        print(e)
        raise

    finally:
        cur.execute("PRAGMA foreign_keys = ON;")


if __name__ == "__main__":
    conn = sqlite3.connect(DB_PATH)
    try:
        migrate(conn)
    finally:
        conn.close()
