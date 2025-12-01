import seaborn as sns
import matplotlib.pyplot as plt
import pandas as pd

# ============================
# Datos
# ============================

sin_star = {
    "azar": 0.0004461689702474797,
    "top": 0.0019452936499637326,
    "perfiles_0.9": 0.004288807701891942,
    "als": 0.002747407493942262,
    "transformers": 0.007845055395712492,
    "pares": 0.004054532224231549,
}

con_star = {
    "transformers": 0.08237739798366873,
    "als": 0.08865903947501001,
    "perfiles_0.9": 0.13021445770321408,
    "pares": 0.15509507299586953,
    "top": 0.24734742882188274,
    "azar": 0.05291509573349066,
}

df1 = pd.DataFrame(list(sin_star.items()), columns=["Modelo", "Score"]).sort_values(
    "Score", ascending=False
)
df2 = pd.DataFrame(list(con_star.items()), columns=["Modelo", "Score"]).sort_values(
    "Score", ascending=False
)
sns.set_theme()

# ============================
# Gráfico 1
# ============================
plt.figure(figsize=(10, 5))
sns.barplot(data=df1, x="Modelo", y="Score", color=sns.color_palette("Blues_d")[2])
plt.title("Performance sin considerar estrellas")
plt.ylabel("Score")
plt.xlabel("Modelo")
plt.xticks(rotation=30)
plt.tight_layout()
plt.show()

# ============================
# Gráfico 2
# ============================
plt.figure(figsize=(10, 5))
sns.barplot(data=df2, x="Modelo", y="Score", color=sns.color_palette("Blues_d")[2])
plt.title("Performance considerando estrellas")
plt.ylabel("Score")
plt.xlabel("Modelo")
plt.xticks(rotation=30)
plt.tight_layout()
plt.show()
