import sqlite3
import csv

DB_PATH = "datos/state_t.db"

CSV_PATH = "repos_about.csv"

QUERY = """
SELECT
    id_repo,
    about
FROM repos
WHERE about IS NOT NULL
  AND TRIM(about) != '';
"""


def export_repos_about(db_path=DB_PATH, csv_path=CSV_PATH):
    con = sqlite3.connect(db_path)
    cur = con.cursor()

    cur.execute(QUERY)
    rows = cur.fetchall()
    col_names = [desc[0] for desc in cur.description]

    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(col_names)
        writer.writerows(rows)

    con.close()


if __name__ == "__main__":
    export_repos_about()
    print(f"Exportado a {CSV_PATH}")
