#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import sqlite3
from pathlib import Path

DB_PATH = Path("datos/state.db")  # ajusta si es necesario


def vaciar_tablas(conn: sqlite3.Connection):
    cur = conn.cursor()

    try:
        conn.execute("BEGIN;")

        # VACIAR TABLAS
        tablas = ["issues", "contributors", "forks", "stargazers"]
        for tabla in tablas:
            print(f"Vaciando tabla: {tabla}")
            cur.execute(f"DELETE FROM {tabla};")

        conn.commit()
        print("Tablas vaciadas correctamente.")

        # Recuperar espacio en disco
        print("Ejecutando VACUUM (puede tardar un poco)...")
        conn.execute("VACUUM;")

        print("VACUUM completado. La base quedó compactada.")

    except Exception as e:
        conn.rollback()
        print("Error, se hizo ROLLBACK:")
        print(e)
        raise


if __name__ == "__main__":
    conn = sqlite3.connect(DB_PATH)
    try:
        vaciar_tablas(conn)
    finally:
        conn.close()
