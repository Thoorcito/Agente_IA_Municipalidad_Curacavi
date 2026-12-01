"""Métricas de observabilidad (EP3) calculadas a partir del log JSONL y del resumen de escenarios.

Métricas implementadas (ver informe EP3):
  1. Precisión: % de escenarios con la acción esperada, por variante de datos.
  2. Consistencia: % de escenarios cuya decisión (regla + acción) es idéntica en todas las variantes y
     repeticiones; y determinismo (idéntica entre repeticiones de la MISMA variante).
  3. Frecuencia de errores: excepciones, herramientas que fallan (ok=False), citas inválidas y
     respaldos del LLM, por cada 100 turnos.
  4. Latencia: p50 / p95 / máx. por turno, por nodo del grafo y por herramienta.
  5. Uso de recursos: CPU por turno (ms) y memoria residente del proceso (MB).
"""
import pandas as pd


def percentiles(serie: pd.Series) -> dict:
    s = serie.dropna()
    if s.empty:
        return {"n": 0, "p50": None, "p95": None, "max": None, "media": None}
    return {"n": int(s.size), "p50": round(s.quantile(0.5), 2), "p95": round(s.quantile(0.95), 2),
            "max": round(s.max(), 2), "media": round(s.mean(), 2)}


def precision_por_variante(escenarios: pd.DataFrame) -> pd.DataFrame:
    g = escenarios.groupby("variante", sort=False)
    return pd.DataFrame({
        "precision_accion": g["accion_ok"].mean().round(3),
        "precision_regla": g["regla_ok"].mean().round(3),
        "herramientas_ok": g["herramientas_ok"].mean().round(3),
        "escrituras_ok": g["escrituras_ok"].mean().round(3),
        "n": g.size(),
    }).reset_index()


def consistencia(escenarios: pd.DataFrame) -> dict:
    escenarios = escenarios.assign(decision=escenarios["regla"].astype(str) + "/" + escenarios["accion"].astype(str))
    por_escenario = escenarios.groupby("id")["decision"].nunique()
    determinismo = escenarios.groupby(["id", "variante"])["decision"].nunique()
    inestables = por_escenario[por_escenario > 1].index.tolist()
    return {"consistencia_entre_variantes": round((por_escenario == 1).mean(), 3),
            "determinismo_entre_repeticiones": round((determinismo == 1).mean(), 3),
            "escenarios_inestables": inestables, "n_escenarios": int(por_escenario.size)}


def matriz_consistencia(escenarios: pd.DataFrame) -> pd.DataFrame:
    """Escenario × variante: 1 si la acción fue la esperada en todas las repeticiones."""
    return escenarios.pivot_table(index="id", columns="variante", values="accion_ok", aggfunc="min", sort=False)


def errores(trazas: pd.DataFrame) -> pd.DataFrame:
    turnos = trazas[trazas["tipo"] == "turno"]
    n = max(len(turnos), 1)
    herr = trazas[trazas["tipo"] == "herramienta"]
    filas = [
        ("Excepciones en el turno", int((turnos["estado"] == "error").sum())),
        ("Nodos con error", int(((trazas["tipo"] == "nodo") & (trazas["estado"] == "error")).sum())),
        ("Herramientas con ok=False", int((herr["estado"] == "fallo").sum())),
        ("Herramientas con excepción", int((herr["estado"] == "error").sum())),
        ("Citas inválidas", int((turnos["cita_valida"] == False).sum())),   # noqa: E712
        ("Respaldo sin LLM (aviso_llm)", int(turnos["aviso_llm"].notna().sum()) if "aviso_llm" in turnos else 0),
        ("Turnos con replanificación", int((turnos["replanificaciones"] > 0).sum())),
    ]
    df = pd.DataFrame(filas, columns=["tipo_error", "cantidad"])
    df["por_100_turnos"] = (df["cantidad"] / n * 100).round(2)
    return df


def latencias(trazas: pd.DataFrame, tipo: str) -> pd.DataFrame:
    sub = trazas[trazas["tipo"] == tipo]
    filas = [{"nombre": nombre, **percentiles(g["ms"])} for nombre, g in sub.groupby("nombre")]
    return pd.DataFrame(filas).sort_values("p95", ascending=False) if filas else pd.DataFrame()


def recursos(trazas: pd.DataFrame) -> dict:
    turnos = trazas[trazas["tipo"] == "turno"]
    return {"cpu_ms": percentiles(turnos["cpu_ms"]), "rss_mb_inicial": float(turnos["rss_mb"].iloc[0]),
            "rss_mb_final": float(turnos["rss_mb"].iloc[-1]), "rss_mb_max": float(turnos["rss_mb"].max())}
