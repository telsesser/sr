import os
import json
import numpy as np
import tensorflow as tf
from tensorflow.keras.utils import plot_model

ARTIFACT_DIR = "recommender_artifacts"


def load_recommender_nn(artifact_dir):
    model = tf.keras.models.load_model(os.path.join(artifact_dir, "model.keras"))

    repo_content_matrix = np.load(os.path.join(artifact_dir, "repo_content_matrix.npy"))
    emb_dim = repo_content_matrix.shape[1]

    with open(os.path.join(artifact_dir, "lang_cols.json")) as f:
        lang_cols = json.load(f)

    with open(os.path.join(artifact_dir, "user_id_to_idx.json")) as f:
        user_id_to_idx = json.load(f)
    with open(os.path.join(artifact_dir, "repo_id_to_idx.json")) as f:
        repo_id_to_idx = json.load(f)

    with open(os.path.join(artifact_dir, "rating_norm.json")) as f:
        rating_meta = json.load(f)
    rating_mean = rating_meta["rating_mean"]
    rating_std = rating_meta["rating_std"]

    repos_features = None
    df_ratings = None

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


# ==============================
# Cargar modelo y graficarlo
# ==============================
pack = load_recommender_nn(ARTIFACT_DIR)
model = pack["model"]

plot_model(
    model,
    to_file="modelo.png",
    show_shapes=True,
    show_layer_names=True,
    expand_nested=True,
    dpi=120,
)

print("Gráfico de arquitectura guardado como modelo.png")
