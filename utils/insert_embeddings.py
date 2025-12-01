import sqlite3
import json
import numpy as np
import pandas as pd

DB_PATH = "datos/state_t.db"
IDS_CSV = "repo_ids.csv"
EMB_NPY = "repo_bert_embeddings.npy"


def save_embeddings_to_sqlite(db_path=DB_PATH, ids_csv=IDS_CSV, emb_npy=EMB_NPY):
    ids = pd.read_csv(ids_csv)["id_repo"].tolist()
    emb = np.load(emb_npy)

    assert len(ids) == emb.shape[0], "Mismatch entre ids y embeddings"

    con = sqlite3.connect(db_path)
    cur = con.cursor()

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS repo_embeddings_minilm (
            id_repo   INTEGER PRIMARY KEY,
            embedding TEXT
        );
    """
    )

    rows = [(int(i), json.dumps(vec.tolist())) for i, vec in zip(ids, emb)]

    cur.executemany(
        "INSERT OR REPLACE INTO repo_embeddings_minilm (id_repo, embedding) VALUES (?, ?)",
        rows,
    )

    con.commit()
    con.close()
    print(f"Guardados {len(rows)} embeddings en repo_embeddings_minilm")


if __name__ == "__main__":
    save_embeddings_to_sqlite()
