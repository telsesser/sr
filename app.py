from flask import Flask, request, render_template, make_response, redirect
import recomendar
from datetime import datetime
import json


app = Flask(__name__)
app.debug = True


@app.template_filter("tsfmt")
def tsfmt(value, fmt="%d/%m/%Y"):
    if value is None:
        return ""
    value = int(value)
    if value > 1_000_000_000_000:  # ms -> s
        value = value / 1000
    return datetime.fromtimestamp(value).strftime(fmt)


@app.get("/")
def get_index():
    return render_template("login.html")


@app.post("/")
def post_index():
    user = request.form.get("user", None)

    if user:
        try:
            data, id_user = recomendar.process_single_user(user, get_data=True)
        except Exception as e:
            if "Not Found" in str(e):
                return render_template(
                    "login.html", error="⚠️ Usuario no encontrado en GitHub"
                )
            else:
                raise
        res = make_response(redirect("/recomendaciones"))
        res.set_cookie("id_user", str(id_user))
        res.set_cookie("user_name", user)
        res.set_cookie("user_data", json.dumps(data))
        return res
        # render_template("user_info.html", user=user, data=data)
    return render_template("login.html")


@app.get("/recomendaciones")
def get_recomendaciones():
    id_user = request.cookies.get("id_user")
    user_name = request.cookies.get("user_name")
    raw = request.cookies.get("user_data", {})
    user_data = json.loads(raw)
    if id_user is None:
        # Manejo simple, ajustá como quieras
        return redirect("/login")

    id_user = int(id_user)

    secciones_ids = recomendar.recomendar_mix(id_user)

    all_ids = sorted({rid for ids in secciones_ids.values() for rid in ids})
    if all_ids:
        recomendar.insertar_vistos(id_repos=all_ids, id_user=id_user)
    repos = recomendar.datos_repos(all_ids)
    repos_by_id = {r["id_repo"]: r for r in repos}

    sections = [
        {
            "key": "perfiles",
            "title": "Para vos",
            "subtitle": "Repos recomendados según tus gustos",
            "repos": [
                repos_by_id[rid]
                for rid in secciones_ids.get("perfiles", [])
                if rid in repos_by_id
            ],
        },
        {
            "key": "pares",
            "title": "Otras personas también les interesa",
            "subtitle": "Repos donde personas con intereses similares también participan.",
            "repos": [
                repos_by_id[rid]
                for rid in secciones_ids.get("pares", [])
                if rid in repos_by_id
            ],
        },
        {
            "key": "top",
            "title": "En el top",
            "subtitle": "Repos muy populares en la comunidad.",
            "repos": [
                repos_by_id[rid]
                for rid in secciones_ids.get("top", [])
                if rid in repos_by_id
            ],
        },
    ]

    cant_valorados = len(recomendar.repos_valorados(id_user))
    cant_vistos = len(recomendar.repos_vistos(id_user))

    return render_template(
        "recomendaciones.html",
        sections=sections,
        user=user_name,
        user_info=user_data.get("user"),
        cant_valorados=cant_valorados,
        cant_vistos=cant_vistos,
    )


@app.post("/recomendaciones")
def post_recomendaciones():
    # id_user viene de la cookie (guardado como string)
    id_user = request.cookies.get("id_user")

    # Recorro todos los campos enviados del formulario
    # Esperamos cosas tipo: star_123, issue_123, fork_123, contrib_123
    for key, value in request.form.items():
        # Si el checkbox no está marcado, en general no aparece en request.form,
        # pero por las dudas ignoramos valores vacíos/falsos.
        if not value:
            continue

        # Separar acción e id_repo
        # ejemplo: key = "star_42" -> action="star", id_repo_str="42"
        if "_" not in key:
            continue  # por si hay otros campos en el form
        action, id_repo_str = key.split("_", 1)

        try:
            id_repo = int(id_repo_str)
        except ValueError:
            continue  # defensivo, por si viene algo raro

        # Timestamp "ahora" en UTC (podés cambiar a local si querés)
        now_ts = datetime.utcnow().isoformat()

        # En todas las inserciones usamos el mismo id_user
        # (si lo querés como int en la base)
        id_user_int = int(id_user)

        # Según la acción, llamamos a la función adecuada
        if action == "star":
            # el usuario dice que le daría una star a este repo
            recomendar.insertar_stars(id_user_int, id_repo)

        elif action == "issue":
            # el usuario dice que abriría un issue en este repo
            recomendar.insert_issues(id_user_int, id_repo, now_ts)

        elif action == "fork":
            # el usuario dice que haría fork de este repo
            # id_fork sintético: por ejemplo 0 para "fork hipotético"
            id_fork = 0
            recomendar.insert_fork(id_user_int, id_repo, id_fork)

        elif action == "contrib":
            # el usuario dice que contribuiría con este repo
            # commits = 1 como señal mínima de intención
            commits = 1
            recomendar.insert_contributors(id_user_int, id_repo, commits)

    return make_response(redirect("/recomendaciones"))


@app.get("/recomendaciones/<string:id_repo>")
def get_recomendaciones_libro(id_repo):
    user = request.cookies.get("id_user")
    user_name = request.cookies.get("user_name")

    raw = request.cookies.get("user_data")
    user_data = json.loads(raw) if raw else {}

    try:
        id_repo_int = int(id_repo)
    except ValueError:
        return "id_repo inválido", 400

    # Repos recomendados
    id_repos = recomendar.recomendar_contexto(user, id_repo_int, 9)
    recomendar.insertar_vistos(id_repos=id_repos, id_user=user)
    repos = recomendar.datos_repos(id_repos)

    # Repo base
    repo_base_list = recomendar.datos_repos([id_repo_int])
    repo_base = repo_base_list[0] if repo_base_list else None

    # README (HTML) del repo base
    repo_readme_html = recomendar.get_repo_readme(id_repo_int)

    cant_valorados = len(recomendar.repos_valorados(user))
    cant_vistos = len(recomendar.repos_vistos(user))

    return render_template(
        "recomendaciones_repo.html",
        repo_base=repo_base,
        repo_readme_html=repo_readme_html,
        repos_recomendados=repos,
        user=user_name,
        user_info=user_data.get("user", {}),
        cant_valorados=cant_valorados,
        cant_vistos=cant_vistos,
    )


@app.get("/reset")
def get_reset():
    user = request.cookies.get("id_user")
    recomendar.reset_usuario(user)
    return make_response(redirect("/recomendaciones"))


if __name__ == "__main__":
    app.run()
