"""EP3 · Ejecuta los 22 escenarios con variabilidad de datos y deja las trazas para el dashboard.

Uso (desde APP_AGENTE_CURACAVI/):
    python -m scripts.observabilidad --offline                 # sin LLM, embeddings por hashing
    python -m scripts.observabilidad                           # con el LLM de OpenRouter (gasta cuota)
    python -m scripts.observabilidad --offline --repeticiones 5 --variantes original errores_tipeo

Salida en EVIDENCIAS_TEST/observabilidad/<etiqueta>/:
    trazas.jsonl            un evento por nodo, herramienta, llamada al LLM y turno
    escenarios.csv          esperado vs. obtenido por escenario, variante y repetición
    metricas.json           resumen de las cinco métricas
Luego:  streamlit run dashboard_observabilidad.py
"""
import argparse
import json
import time

import pandas as pd

from agente.adaptadores.entrada import evaluacion as ev
from agente.adaptadores.salida.observabilidad import TrazadorJSONL, leer_log
from agente.adaptadores.salida.observabilidad import metricas as m
from agente.adaptadores.salida.observabilidad.variantes import VARIANTES, aplicar
from agente.configuracion import settings
from agente.configuracion.contenedor import crear_agente, crear_contenedor

SALIDA = settings.EVIDENCIAS_DIR / "observabilidad"


def ejecutar(escenario: dict, variante: str, repeticion: int, contenedor, crear, trazador: TrazadorJSONL) -> dict:
    """Corre los turnos de un escenario registrando cada turno en la traza."""
    contenedor.registro.inicializar(contenedor.fecha())
    agente = crear()
    hilo = f"obs-{escenario['id']}-{variante}-{repeticion}-{time.time_ns()}"
    salida, error = None, None
    inicio_escenario = time.perf_counter()
    for i, turno in enumerate(escenario["turnos"]):
        if turno.get("reiniciar_agente"):
            agente = crear(agente.checkpointer)
        contenedor.condiciones.clear()
        contenedor.condiciones.update(turno.get("condiciones", {}))
        ctx = trazador.iniciar_turno(hilo, escenario=escenario["id"], variante=variante, repeticion=repeticion,
                                     n_turno=i + 1, texto=turno["texto"][:160])
        try:
            salida = agente.conversar(turno["texto"], hilo, turno["vecino_id"])
            if salida.get("pendiente_aprobacion") is not None:
                trazador.cerrar_turno(ctx, salida)
                ctx = trazador.iniciar_turno(hilo, escenario=escenario["id"], variante=variante,
                                             repeticion=repeticion, n_turno=i + 1, texto="[aprobación del funcionario]")
                salida = agente.resolver_aprobacion(hilo, turno.get("aprobar", True))
            trazador.cerrar_turno(ctx, salida)
        except Exception as e:   # se registra y se sigue: un escenario no debe detener la medición
            trazador.cerrar_turno(ctx, salida, error=e)
            error = e
            break
    contenedor.condiciones.clear()
    esp = escenario["esperado"]
    salida = salida or {}
    decision = salida.get("decision") or {}
    llamadas = [o["herramienta"] for o in salida.get("observaciones", [])]
    escrituras = [o["herramienta"] for o in salida.get("observaciones", []) if o.get("tipo") == "escritura"]
    fila = {
        "id": escenario["id"], "variante": variante, "repeticion": repeticion,
        "descripcion": escenario["descripcion"], "texto_primer_turno": escenario["turnos"][0]["texto"],
        "regla_esperada": esp["regla"], "regla": decision.get("regla_id"),
        "accion_esperada": esp["accion"], "accion": decision.get("accion"),
        "regla_ok": decision.get("regla_id") == esp["regla"], "accion_ok": decision.get("accion") == esp["accion"],
        "herramientas_ok": set(esp["herramientas"]) <= set(llamadas),
        "escrituras_ok": set(escrituras) == set(esp["escrituras"]),
        "replanificaciones": salida.get("replanificaciones", 0),
        "intencion": (salida.get("percepcion") or {}).get("intencion"),
        "tramite_detectado": (salida.get("percepcion") or {}).get("tramite_id"),
        "cita_valida": (salida.get("validacion") or {}).get("cita_valida"),
        "ms_escenario": round((time.perf_counter() - inicio_escenario) * 1000, 1),
        "error": f"{type(error).__name__}: {error}" if error else None,
    }
    trazador.anotar(tipo="escenario", nombre=escenario["id"], estado="ok" if fila["accion_ok"] else "desvio",
                    ms=fila["ms_escenario"], regla_esperada=esp["regla"], regla=fila["regla"],
                    accion_esperada=esp["accion"], accion=fila["accion"])
    return fila


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Sin LLM y con embeddings por hashing")
    parser.add_argument("--repeticiones", type=int, default=3)
    parser.add_argument("--variantes", nargs="*", default=list(VARIANTES))
    parser.add_argument("--etiqueta", default="actual",
                        help="Subcarpeta de la corrida (p. ej. antes_correccion / despues_correccion)")
    args = parser.parse_args(argv)
    salida = SALIDA / args.etiqueta
    salida.mkdir(parents=True, exist_ok=True)
    ruta_log = salida / "trazas.jsonl"
    ruta_log.unlink(missing_ok=True)

    proveedor = "offline" if args.offline else settings.EMBEDDINGS_PROVIDER
    t0 = time.perf_counter()
    contenedor = crear_contenedor(proveedor_embeddings=proveedor, reiniciar=True)
    arranque_ms = round((time.perf_counter() - t0) * 1000, 1)
    llm = None
    if not args.offline:
        from agente.adaptadores.salida.llm.cliente import llm_del_agente
        llm = llm_del_agente()
    trazador = TrazadorJSONL(ruta_log)
    trazador.anotar(tipo="arranque", nombre="crear_contenedor", estado="ok", ms=arranque_ms,
                    modo="offline" if args.offline else "llm", embeddings=proveedor)

    def crear(checkpointer=None):
        return crear_agente(contenedor, llm=llm, checkpointer=checkpointer, callbacks=[trazador])

    filas = []
    escenarios = ev.cargar_escenarios()
    for rep in range(1, args.repeticiones + 1):
        for variante in args.variantes:
            for e in escenarios:
                filas.append(ejecutar(aplicar(e, variante), variante, rep, contenedor, crear, trazador))
        print(f"repetición {rep}/{args.repeticiones} lista")

    df = pd.DataFrame(filas)
    df.to_csv(salida / "escenarios.csv", index=False)
    trazas = leer_log(ruta_log)
    resumen = {
        "etiqueta": args.etiqueta, "modo": "offline" if args.offline else "llm", "embeddings": proveedor, "arranque_ms": arranque_ms,
        "n_ejecuciones": len(df), "n_turnos": int((trazas["tipo"] == "turno").sum()), "n_eventos": len(trazas),
        "precision": m.precision_por_variante(df).to_dict(orient="records"),
        "consistencia": m.consistencia(df),
        "errores": m.errores(trazas).to_dict(orient="records"),
        "latencia_turno_ms": m.percentiles(trazas.loc[trazas["tipo"] == "turno", "ms"]),
        "latencia_nodos": m.latencias(trazas, "nodo").to_dict(orient="records"),
        "latencia_herramientas": m.latencias(trazas, "herramienta").to_dict(orient="records"),
        "recursos": m.recursos(trazas),
    }
    (salida / "metricas.json").write_text(json.dumps(resumen, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(m.precision_por_variante(df).to_string(index=False))
    print(json.dumps(resumen["consistencia"], ensure_ascii=False))
    print(m.errores(trazas).to_string(index=False))
    return resumen


if __name__ == "__main__":
    main()
