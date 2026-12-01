"""EP3 · Dashboard de observabilidad del agente de trámites (Streamlit + Altair).

Uso (desde APP_AGENTE_CURACAVI/):
    python -m scripts.observabilidad --offline --etiqueta despues_correccion   # genera las trazas
    streamlit run dashboard_observabilidad.py --server.port 8502

Lee EVIDENCIAS_TEST/observabilidad/<corrida>/ (trazas.jsonl, escenarios.csv, metricas.json) y los
registros históricos con LLM de EVIDENCIAS_TEST/evaluaciones/ (EP2).
"""
import json
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from agente.adaptadores.salida.observabilidad import leer_log
from agente.adaptadores.salida.observabilidad import metricas as m
from agente.configuracion import settings

OBS = settings.EVIDENCIAS_DIR / "observabilidad"
HIST = settings.EVIDENCIAS_DIR / "evaluaciones"
AZUL, NARANJA, GRIS = "#257de0", "#f47230", "#8a8a8a"
COLOR_CORRIDA = alt.Scale(domain=["antes_correccion", "despues_correccion"], range=[NARANJA, AZUL])
ORDEN_VARIANTES = ["original", "sin_tildes", "mayusculas", "ruido_cortesia", "estilo_chat", "errores_tipeo",
                   "errores_tipeo_fuerte"]

st.set_page_config(page_title="Observabilidad · Agente Curacaví", layout="wide")


@st.cache_data
def cargar(corrida: str):
    carpeta = OBS / corrida
    return (leer_log(carpeta / "trazas.jsonl"), pd.read_csv(carpeta / "escenarios.csv"),
            json.loads((carpeta / "metricas.json").read_text(encoding="utf-8")))


corridas = sorted(p.name for p in OBS.iterdir() if (p / "trazas.jsonl").exists()) if OBS.exists() else []
if not corridas:
    st.error("No hay trazas. Ejecute: python -m scripts.observabilidad --offline")
    st.stop()

st.title("Observabilidad del agente de trámites · Municipalidad de Curacaví")
st.caption("ISY0101 · EP3 — precisión, consistencia, errores, latencia y recursos medidos desde las trazas de ejecución")

# --- filtros en una fila -------------------------------------------------------------------------
f1, f2 = st.columns([1, 3])
corrida = f1.selectbox("Corrida", corridas, index=corridas.index("despues_correccion") if "despues_correccion" in corridas else 0)
trazas, escenarios, met = cargar(corrida)
variantes_disp = [v for v in ORDEN_VARIANTES if v in set(escenarios["variante"])]
variantes = f2.multiselect("Variantes de datos", variantes_disp, default=variantes_disp)
esc = escenarios[escenarios["variante"].isin(variantes)]
tr = trazas[trazas["variante"].isin(variantes) | trazas["variante"].isna()]
turnos = tr[tr["tipo"] == "turno"]

# --- KPIs ---------------------------------------------------------------------------------------
cons = m.consistencia(esc)
err = m.errores(tr)
excepciones = int(err.loc[err.tipo_error.isin(["Excepciones en el turno", "Nodos con error", "Herramientas con excepción"]), "cantidad"].sum())
k = st.columns(6)
k[0].metric("Precisión de decisión", f"{esc['accion_ok'].mean():.1%}", help="Acción = la esperada (n ejecuciones de escenario)")
k[1].metric("Consistencia entre variantes", f"{cons['consistencia_entre_variantes']:.1%}",
            help="Escenarios con la misma regla y acción en todas las variantes y repeticiones")
k[2].metric("Excepciones", excepciones, help="Turnos, nodos o herramientas que lanzaron excepción")
k[3].metric("Latencia p95 por turno", f"{turnos['ms'].quantile(.95):.1f} ms")
k[4].metric("CPU p50 por turno", f"{turnos['cpu_ms'].median():.1f} ms")
k[5].metric("Memoria del proceso", f"{turnos['rss_mb'].iloc[-1]:.0f} MB", f"{turnos['rss_mb'].iloc[-1] - turnos['rss_mb'].iloc[0]:+.1f} MB", delta_color="inverse")
st.caption(f"Modo: **{met['modo']}** · embeddings: {met['embeddings']} · {len(esc)} ejecuciones de escenario · "
           f"{len(turnos)} turnos · {len(tr)} eventos de traza · arranque {met['arranque_ms'] / 1000:.1f} s")

t1, t2, t3, t4, t5 = st.tabs(["Precisión y consistencia", "Latencia", "Errores y trazas", "Recursos",
                              "Registros con LLM (EP2)"])

# --- 1. precisión y consistencia ------------------------------------------------------------------
with t1:
    filas = []
    for c in corridas:
        if c.startswith(("antes", "despues")):
            _, e, _ = cargar(c)
            p = m.precision_por_variante(e[e["variante"].isin(variantes)])
            filas.append(p.assign(corrida=c))
    comp = pd.concat(filas)
    st.subheader("Precisión de decisión por variante de datos: antes vs. después de la corrección")
    barras = alt.Chart(comp).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4).encode(
        x=alt.X("variante:N", sort=ORDEN_VARIANTES, title=None, axis=alt.Axis(labelAngle=0)),
        xOffset=alt.XOffset("corrida:N"),
        y=alt.Y("precision_accion:Q", title="Precisión (acción correcta)", axis=alt.Axis(format="%"), scale=alt.Scale(domain=[0, 1])),
        color=alt.Color("corrida:N", scale=COLOR_CORRIDA, legend=alt.Legend(orient="top", title=None)),
        tooltip=["corrida", "variante", alt.Tooltip("precision_accion:Q", format=".1%"), "n"],
    ).properties(height=300)
    st.altair_chart(barras, use_container_width=True)

    st.subheader(f"Matriz escenario × variante ({corrida})")
    mat = esc.groupby(["id", "variante"]).agg(acierto=("accion_ok", "min"), regla=("regla", "first"),
                                              esperada=("regla_esperada", "first")).reset_index()
    mat["resultado"] = mat["acierto"].map({True: "Correcta", False: "Desvío"})
    calor = alt.Chart(mat).mark_rect(stroke="white", strokeWidth=2).encode(
        x=alt.X("variante:N", sort=ORDEN_VARIANTES, title=None, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("id:N", title=None),
        color=alt.Color("resultado:N", scale=alt.Scale(domain=["Correcta", "Desvío"], range=["#cfe3f8", NARANJA]),
                        legend=alt.Legend(orient="top", title=None)),
        tooltip=["id", "variante", "esperada", "regla", "resultado"],
    ).properties(height=520)
    st.altair_chart(calor, use_container_width=True)
    st.caption(f"Determinismo entre repeticiones: {cons['determinismo_entre_repeticiones']:.0%} · "
               f"escenarios inestables: {', '.join(cons['escenarios_inestables']) or 'ninguno'}")

    val = OBS / "validacion_semillas_nuevas.csv"
    if val.exists():
        st.subheader("Validación con errores de tipeo nuevos (5 semillas no usadas al diseñar la corrección)")
        v = pd.read_csv(val).groupby(["version", "variante"], as_index=False).agg(precision=("precision", "mean"),
                                                                                  privacidad_R1=("r1_ok", "mean"), n=("n", "sum"))
        st.dataframe(v.style.format({"precision": "{:.1%}", "privacidad_R1": "{:.0%}"}), hide_index=True)

# --- 2. latencia --------------------------------------------------------------------------------
with t2:
    c1, c2 = st.columns(2)
    lat_n = m.latencias(tr, "nodo").melt(id_vars="nombre", value_vars=["p50", "p95"], var_name="percentil", value_name="ms")
    c1.subheader("Latencia por nodo del grafo")
    c1.altair_chart(alt.Chart(lat_n).mark_bar(cornerRadiusEnd=4).encode(
        y=alt.Y("nombre:N", sort="-x", title=None, axis=alt.Axis(labelLimit=240)), yOffset="percentil:N", x=alt.X("ms:Q", title="ms"),
        color=alt.Color("percentil:N", scale=alt.Scale(domain=["p50", "p95"], range=["#9cc5f2", AZUL]),
                        legend=alt.Legend(orient="top", title=None)),
        tooltip=["nombre", "percentil", alt.Tooltip("ms:Q", format=".2f")]).properties(height=520), use_container_width=True)
    lat_h = m.latencias(tr, "herramienta").melt(id_vars=["nombre", "n"], value_vars=["p50", "p95"], var_name="percentil", value_name="ms")
    c2.subheader("Latencia por herramienta")
    c2.altair_chart(alt.Chart(lat_h).mark_bar(cornerRadiusEnd=4).encode(
        y=alt.Y("nombre:N", sort="-x", title=None, axis=alt.Axis(labelLimit=240)), yOffset="percentil:N", x=alt.X("ms:Q", title="ms"),
        color=alt.Color("percentil:N", scale=alt.Scale(domain=["p50", "p95"], range=["#9cc5f2", AZUL]),
                        legend=alt.Legend(orient="top", title=None)),
        tooltip=["nombre", "percentil", alt.Tooltip("ms:Q", format=".2f"), "n"]).properties(height=520), use_container_width=True)

    st.subheader("Deriva: latencia de buscar_casos_similares a lo largo de la corrida")
    h = tr[(tr["tipo"] == "herramienta") & (tr["nombre"] == "buscar_casos_similares")].reset_index(drop=True)
    h["llamada"] = h.index + 1
    h["media_movil"] = h["ms"].rolling(25, min_periods=5).median()
    base = alt.Chart(h).encode(x=alt.X("llamada:Q", title="N.° de llamada (orden de ejecución)"))
    st.altair_chart((base.mark_circle(size=40, color="#9cc5f2", opacity=.6).encode(
        y=alt.Y("ms:Q", title="ms"), tooltip=["llamada", "escenario", "variante", alt.Tooltip("ms:Q", format=".2f")])
        + base.mark_line(color=AZUL, strokeWidth=2).encode(y="media_movil:Q")).properties(height=280),
        use_container_width=True)
    st.caption("La memoria episódica (índice casos_resueltos) crece con cada caso cerrado y no se depura: "
               "la búsqueda se vuelve más lenta con el uso.")

    st.subheader("Latencia por turno según escenario")
    st.altair_chart(alt.Chart(turnos).mark_boxplot(color=AZUL, size=14).encode(
        x=alt.X("escenario:N", title=None, axis=alt.Axis(labelAngle=0)), y=alt.Y("ms:Q", title="ms por turno"),
        tooltip=["escenario"]).properties(height=280), use_container_width=True)

# --- 3. errores y trazas ------------------------------------------------------------------------
with t3:
    c1, c2 = st.columns([1, 2])
    c1.subheader("Frecuencia de errores y eventos anómalos")
    c1.dataframe(err, hide_index=True)
    fallos = tr[tr["estado"].isin(["fallo", "error"])].groupby(["tipo", "nombre", "detalle"], dropna=False).size().reset_index(name="n")
    c1.dataframe(fallos, hide_index=True)
    c2.subheader("Desvíos: esperado vs. obtenido")
    desv = esc[~esc["accion_ok"]].drop_duplicates(["id", "variante"])
    c2.dataframe(desv[["id", "variante", "regla_esperada", "regla", "accion", "intencion", "tramite_detectado",
                       "texto_primer_turno"]], hide_index=True, height=300)

    st.subheader("Explorar la traza de un turno")
    e1, e2, e3 = st.columns(3)
    sel_e = e1.selectbox("Escenario", sorted(turnos["escenario"].dropna().unique()))
    sel_v = e2.selectbox("Variante", [v for v in variantes if v in set(turnos[turnos.escenario == sel_e].variante)])
    ids = turnos[(turnos.escenario == sel_e) & (turnos.variante == sel_v) & (turnos.repeticion == 1)]
    sel_t = e3.selectbox("Turno", ids["turno_id"].tolist(), format_func=lambda x: f"{x} · {ids.set_index('turno_id').loc[x, 'regla']}")
    traza = tr[tr["turno_id"] == sel_t].copy()
    st.write(f"**Mensaje:** {traza['texto'].iloc[0]}")
    traza["inicio"] = range(len(traza))
    st.dataframe(traza[["ts", "tipo", "nombre", "estado", "ms", "detalle", "regla", "accion", "cpu_ms", "rss_mb"]],
                 hide_index=True)

# --- 4. recursos --------------------------------------------------------------------------------
with t4:
    tu = turnos.reset_index(drop=True)
    tu["turno_n"] = tu.index + 1
    c1, c2 = st.columns(2)
    c1.subheader("Memoria residente del proceso (MB)")
    c1.altair_chart(alt.Chart(tu).mark_line(color=AZUL, strokeWidth=2).encode(
        x=alt.X("turno_n:Q", title="Turno"), y=alt.Y("rss_mb:Q", title="MB", scale=alt.Scale(zero=False)),
        tooltip=["turno_n", "escenario", "variante", "rss_mb"]).properties(height=280), use_container_width=True)
    c2.subheader("CPU consumida por turno (ms)")
    c2.altair_chart(alt.Chart(tu).mark_bar(color=AZUL, cornerRadiusTopLeft=4, cornerRadiusTopRight=4).encode(
        x=alt.X("cpu_ms:Q", bin=alt.Bin(maxbins=30), title="ms de CPU"), y=alt.Y("count():Q", title="Turnos"),
        tooltip=[alt.Tooltip("count():Q", title="turnos")]).properties(height=280), use_container_width=True)
    reparto = tr[tr["tipo"] == "nodo"].groupby("nombre", as_index=False)["ms"].sum()
    reparto["proporcion"] = reparto["ms"] / reparto["ms"].sum()
    st.subheader("¿Dónde se va el tiempo del grafo? (proporción del total)")
    st.altair_chart(alt.Chart(reparto).mark_bar(color=AZUL, cornerRadiusEnd=4).encode(
        y=alt.Y("nombre:N", sort="-x", title=None), x=alt.X("proporcion:Q", axis=alt.Axis(format="%"), title=None),
        tooltip=["nombre", alt.Tooltip("proporcion:Q", format=".1%"), alt.Tooltip("ms:Q", format=".0f")]).properties(height=240),
        use_container_width=True)

# --- 5. registros históricos con LLM --------------------------------------------------------------
with t5:
    st.caption("Registros de la EP2 ejecutados con el LLM real (nvidia/nemotron vía OpenRouter) y el juez recursive/flint.")
    r = pd.read_csv(HIST / "respuestas_llm.csv")
    c1, c2 = st.columns(2)
    c1.subheader("Latencia por pregunta (s), según modo de redacción")
    c1.altair_chart(alt.Chart(r).mark_bar(cornerRadiusEnd=4).encode(
        y=alt.Y("id:N", sort="-x", title=None), x=alt.X("latencia_s:Q", title="segundos"),
        color=alt.Color("modo_redaccion:N", scale=alt.Scale(domain=["llm", "plantilla"], range=[AZUL, GRIS]),
                        legend=alt.Legend(orient="top", title=None)),
        tooltip=["id", "categoria", "modo_redaccion", "latencia_s", "correctness", "faithfulness"]).properties(height=420),
        use_container_width=True)
    q = r.melt(id_vars=["id", "categoria"], value_vars=["correctness", "faithfulness"], var_name="metrica", value_name="puntaje").dropna()
    c2.subheader("Correctness y faithfulness del juez (n = 12 interpretables de 18)")
    c2.altair_chart(alt.Chart(q).mark_bar(cornerRadiusEnd=4).encode(
        y=alt.Y("id:N", title=None), yOffset="metrica:N", x=alt.X("puntaje:Q", scale=alt.Scale(domain=[0, 1]), title="puntaje"),
        color=alt.Color("metrica:N", scale=alt.Scale(domain=["correctness", "faithfulness"], range=[AZUL, NARANJA]),
                        legend=alt.Legend(orient="top", title=None)),
        tooltip=["id", "categoria", "metrica", "puntaje"]).properties(height=420), use_container_width=True)
    lp = pd.read_csv(HIST / "llm_puro.csv")
    el, eo = pd.read_csv(HIST / "escenarios_llm.csv"), pd.read_csv(HIST / "escenarios_offline.csv")
    resumen = pd.DataFrame([
        {"medición": "Escenarios sin LLM (22)", "latencia p50 s": eo.latencia_s.median(), "latencia máx. s": eo.latencia_s.max()},
        {"medición": "Escenarios con LLM (22)", "latencia p50 s": el.latencia_s.median(), "latencia máx. s": el.latencia_s.max()},
        {"medición": "Respuestas redactadas por LLM (15)", "latencia p50 s": r[r.modo_redaccion == "llm"].latencia_s.median(),
         "latencia máx. s": r[r.modo_redaccion == "llm"].latencia_s.max()},
        {"medición": "Agente LLM puro (3)", "latencia p50 s": lp.latencia_s.median(), "latencia máx. s": lp.latencia_s.max()},
    ])
    st.dataframe(resumen.round(2), hide_index=True)
