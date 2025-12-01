import sqlite3
import pandas as pd
import matplotlib.pyplot as plt

# ============ CONFIG ======================
DB_PATH = "datos/state.db"  # <-- cambiar
TABLE = "repos"
TOP_N = 20
CONVERT_TIMESTAMP = True
# ==========================================

conn = sqlite3.connect(DB_PATH)
df = pd.read_sql_query(f"SELECT * FROM {TABLE}", conn)

if CONVERT_TIMESTAMP:
    for c in df.columns:
        if df[c].dtype in ["int64", "int32", "float64", "float32"] and "at" in c:
            df[c] = pd.to_datetime(df[c], unit="s", errors="ignore")

# solo numéricas
df_num = df.select_dtypes(include=["int64", "float64", "int32", "float32"])

print("\n===== Estadísticas numéricas =====\n")
print(df_num.describe(percentiles=[0.01, 0.1, 0.25, 0.5, 0.75, 0.9, 0.99]))
print("\n==================================\n")

