import seaborn as sns
import matplotlib.pyplot as plt
import pandas as pd

# ---- Datos crudos ----
d1 = {
    "perfiles_0.4": 0.12007776988402379,
    "perfiles_0.5": 0.12555407701337754,
    "perfiles_0.6": 0.13021445770321405,
    "perfiles_0.7": 0.13669985237524612,
    "perfiles_0.8": 0.14404748364508885,
    "perfiles_0.9": 0.14628433050176812,
    "perfiles_0.92": 0.1441825050732504,
    "perfiles_0.93": 0.14294075040793117,
    "perfiles_0.95": 0.13856238566250986,
    "perfiles_0.94": 0.14006140826668365,
    "perfiles_1": 0.12385378260548507,
    "perfiles_0.91": 0.14570959881886036,
    "perfiles_0.85": 0.14191561236181796,
    "perfiles_0.87": 0.14615796613391288,
    "perfiles_0.89": 0.14815201675042458,
}


# ---- Pasar a un DataFrame unificado ----
def parse_dict(d):
    rows = []
    for k, v in d.items():
        # extraer el alfa del string 'perfiles_X'
        alpha = float(k.split("_")[1])
        rows.append({"alpha": alpha, "score": v})
    return rows


df = pd.DataFrame(parse_dict(d1))

# ---- Plot ----
sns.set(style="whitegrid", context="talk")

plt.figure(figsize=(10, 6))
sns.lineplot(data=df.sort_values("alpha"), x="alpha", y="score", marker="o")

plt.title("Evaluación del parámetro α en recomendador_perfiles")
plt.xlabel("α (peso del perfil de topics)")
plt.ylabel("Score obtenido")
plt.tight_layout()
plt.show()
