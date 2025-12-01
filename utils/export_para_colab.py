import sqlite3
import pandas as pd
import sqlite3
import json
import numpy as np
import pandas as pd

DB_PATH = "datos/state_t.db"  # cambia por tu ruta real
CSV_FULL = "ratings_with_langs.csv"  # salida final para subir a Colab


def main():
    con = sqlite3.connect(DB_PATH)

    # 1) Tabla base: user_repo_ratings + info de repo y usuario
    ratings_query = """
    SELECT
        urr.id_user,
        u.user        AS user_login,
        urr.id_repo,
        r.repo        AS repo_name,
        urr.raw_score_int AS rating,
        r.id_language_dominant
    FROM user_repo_ratings AS urr
    JOIN users AS u
        ON urr.id_user = u.id_user
    JOIN repos AS r
        ON urr.id_repo = r.id_repo
    WHERE urr.raw_score_int IS NOT NULL;
    """

    df_ratings = pd.read_sql(ratings_query, con)

    # 2) Info de lenguajes por repo
    #    Ajusta 'language' si tu columna tiene otro nombre (ej. 'name')
    lang_query = """
    SELECT
        rl.id_repo,
        rl.id_language,
        rl.bytes,
        l.name AS language_name
    FROM repo_languages AS rl
    JOIN languages AS l
        ON rl.id_language = l.id_language;
    """

    df_lang = pd.read_sql(lang_query, con)

    # 3) (Opcional) limitar a los lenguajes más frecuentes
    #    Esto evita que el one-hot tenga cientos de columnas raras
    TOP_K_LANGS = 50  # ajusta según tu caso

    top_langs = (
        df_lang.groupby("language_name")["bytes"]
        .sum()
        .sort_values(ascending=False)
        .head(TOP_K_LANGS)
        .index
    )

    df_lang_top = df_lang[df_lang["language_name"].isin(top_langs)]

    # 4) Multi-one-hot por repo: una columna por lenguaje
    #    Valor 1 si el repo usa ese lenguaje (entre los TOP_K_LANGS)
    df_onehot = (
        df_lang_top.assign(flag=1)
        .pivot_table(
            index="id_repo",
            columns="language_name",
            values="flag",
            fill_value=0,
            aggfunc="max",
        )
        .reset_index()
    )

    # 5) Merge: ratings + one-hot de lenguajes
    df_full = df_ratings.merge(df_onehot, on="id_repo", how="left")

    # Los repos sin lenguajes en TOP_K_LANGS quedan con NaN → 0
    onehot_cols = df_onehot.columns.tolist()
    onehot_cols.remove("id_repo")
    df_full[onehot_cols] = df_full[onehot_cols].fillna(0).astype("int8")

    # 6) Exportar a CSV final
    df_full.to_csv(CSV_FULL, index=False)
    print(f"Exportado a {CSV_FULL}")
    print("Shape final:", df_full.shape)

    TABLE_NAME = "repo_embeddings_minilm"
    IDS_CSV = "repo_ids_embeddings.csv"
    EMB_NPY = "repo_embeddings.npy"
    cur = con.cursor()

    cur.execute(f"SELECT id_repo, embedding FROM {TABLE_NAME};")
    rows = cur.fetchall()
    con.close()

    print(f"Filas leídas de {TABLE_NAME}: {len(rows)}")

    ids = []
    vectors = []

    for id_repo, emb_json in rows:
        if emb_json is None:
            continue
        vec = np.array(json.loads(emb_json), dtype=np.float32)
        ids.append(int(id_repo))
        vectors.append(vec)

    if not vectors:
        raise RuntimeError("No se encontraron embeddings válidos en la tabla.")

    # Verificar dimensiones consistentes
    dim = vectors[0].shape[0]
    for v in vectors:
        if v.shape[0] != dim:
            raise RuntimeError("Dimensiones inconsistentes en embeddings.")

    embeddings = np.vstack(vectors)  # [N, dim]
    print("Shape embeddings:", embeddings.shape)

    # Guardar en disco
    np.save(EMB_NPY, embeddings)
    pd.DataFrame({"id_repo": ids}).to_csv(IDS_CSV, index=False)

    print(f"Guardado {EMB_NPY} (matriz float32) y {IDS_CSV} (ids alineados)")
    con.close()


if __name__ == "__main__":
    main()
