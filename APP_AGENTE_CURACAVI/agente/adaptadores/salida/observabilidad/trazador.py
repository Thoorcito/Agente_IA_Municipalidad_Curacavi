"""Trazabilidad del agente (EP3): registra cada nodo, herramienta y llamada al LLM en un log JSONL.

Es un ADAPTADOR DE SALIDA: un callback de LangChain que el agente recibe por constructor
(AgenteTramites(..., callbacks=[trazador])). No cambia ninguna decisión del agente; solo observa.

Cada línea del log es un evento (span) con este esquema común:
    ts, turno_id, hilo, escenario, variante, repeticion, tipo (nodo | herramienta | llm | turno),
    nombre, ms, estado (ok | fallo | error), detalle

Los eventos de tipo "turno" resumen el mensaje completo: latencia total, regla, acción, modo de
redacción, validez de la cita, replanificaciones, CPU consumida y memoria del proceso.

Equivalente en producción: un exportador OpenTelemetry. Se eligió JSONL porque se lee con pandas,
con Grafana Loki o con Kibana sin cambios, y no requiere infraestructura adicional.
"""
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil
from langchain_core.callbacks import BaseCallbackHandler

# Privacidad: el texto del vecino se guarda enmascarado (RUT, teléfono y correo) y truncado.
MASCARAS = [(re.compile(r"\b\d{1,2}\.?\d{3}\.?\d{3}-[\dkK]\b"), "[RUT]"),
            (re.compile(r"(\+?56\s?)?9\s?\d{4}\s?\d{4}"), "[TELEFONO]"),
            (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[CORREO]")]


def enmascarar(texto: str | None, largo: int = 160) -> str | None:
    if texto is None:
        return None
    for patron, reemplazo in MASCARAS:
        texto = patron.sub(reemplazo, texto)
    return texto[:largo]


NODOS = {"percibir", "diagnosticar", "planificar", "aprobacion", "ejecutar", "responder", "memorizar"}


class TrazadorJSONL(BaseCallbackHandler):
    """Escribe un evento por nodo, herramienta, llamada al LLM y turno en un archivo JSONL."""

    raise_error = False   # un fallo del trazador nunca debe tumbar la atención al vecino

    def __init__(self, ruta: str | Path):
        self.ruta = Path(ruta)
        self.ruta.parent.mkdir(parents=True, exist_ok=True)
        self._abiertos: dict[Any, dict] = {}
        self._lock = threading.Lock()
        self._proceso = psutil.Process(os.getpid())
        self.contexto: dict = {}          # escenario, variante, repetición del turno en curso
        self.turno_id: str | None = None

    # --- contexto del turno -------------------------------------------------------------------------
    def iniciar_turno(self, hilo: str, **contexto) -> dict:
        """Abre un turno: guarda el contexto y las lecturas de recursos de partida."""
        self.turno_id = uuid.uuid4().hex[:12]
        if "texto" in contexto:
            contexto["texto"] = enmascarar(contexto["texto"])
        self.contexto = {"hilo": hilo, **contexto}
        return {"t0": time.perf_counter(), "cpu0": time.process_time(),
                "rss0": self._proceso.memory_info().rss}

    def cerrar_turno(self, inicio: dict, salida: dict | None, error: Exception | None = None) -> dict:
        """Escribe el evento resumen del turno a partir del estado final del agente."""
        salida = salida or {}
        decision = salida.get("decision") or {}
        obs = salida.get("observaciones") or []
        rss = self._proceso.memory_info().rss
        evento = {
            "tipo": "turno", "nombre": "turno", "estado": "error" if error else "ok",
            "ms": round((time.perf_counter() - inicio["t0"]) * 1000, 2),
            "cpu_ms": round((time.process_time() - inicio["cpu0"]) * 1000, 2),
            "rss_mb": round(rss / 2**20, 1), "delta_rss_mb": round((rss - inicio["rss0"]) / 2**20, 2),
            "regla": decision.get("regla_id"), "accion": decision.get("accion"),
            "intencion": (salida.get("percepcion") or {}).get("intencion"),
            "tramite": (salida.get("percepcion") or {}).get("tramite_id"),
            "fuente_nlu": (salida.get("percepcion") or {}).get("fuente_nlu"),
            "modo_redaccion": salida.get("modo_redaccion"), "aviso_llm": salida.get("aviso_llm"),
            "cita_valida": (salida.get("validacion") or {}).get("cita_valida"),
            "replanificaciones": salida.get("replanificaciones", 0),
            "n_herramientas": len(obs), "n_escrituras": sum(o.get("tipo") == "escritura" for o in obs),
            "herramientas_fallidas": [o["herramienta"] for o in obs
                                      if isinstance(o.get("resultado"), dict) and o["resultado"].get("ok") is False],
            "pendiente_aprobacion": salida.get("pendiente_aprobacion") is not None,
            "largo_respuesta": len(salida.get("respuesta") or ""),
            "detalle": f"{type(error).__name__}: {error}" if error else None,
        }
        self._escribir(evento)
        return evento

    def anotar(self, **evento) -> None:
        """Evento libre (p. ej. el resultado esperado vs. obtenido de un escenario)."""
        self._escribir(evento)

    # --- escritura ----------------------------------------------------------------------------------
    def _escribir(self, evento: dict) -> None:
        base = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "turno_id": self.turno_id,
                **self.contexto}
        linea = json.dumps({**base, **evento}, ensure_ascii=False, default=str)
        with self._lock, self.ruta.open("a", encoding="utf-8") as f:
            f.write(linea + "\n")

    def _abrir(self, run_id, tipo: str, nombre: str, **extra) -> None:
        self._abiertos[run_id] = {"tipo": tipo, "nombre": nombre, "t0": time.perf_counter(), **extra}

    def _cerrar(self, run_id, estado: str, **extra) -> None:
        abierto = self._abiertos.pop(run_id, None)
        if abierto is None:
            return
        t0 = abierto.pop("t0")
        self._escribir({**abierto, "estado": estado, "ms": round((time.perf_counter() - t0) * 1000, 2), **extra})

    # --- nodos del grafo (LangGraph emite un "chain" por nodo) ---------------------------------------
    def on_chain_start(self, serialized, inputs, *, run_id, metadata=None, **kwargs):
        nombre = kwargs.get("name") or (serialized or {}).get("name")
        if metadata and metadata.get("langgraph_node") == nombre and nombre in NODOS:
            self._abrir(run_id, "nodo", nombre, paso=metadata.get("langgraph_step"))

    def on_chain_end(self, outputs, *, run_id, **kwargs):
        self._cerrar(run_id, "ok")

    def on_chain_error(self, error, *, run_id, **kwargs):
        # GraphInterrupt (pausa para aprobación humana) no es un error: es el humano en el ciclo.
        estado = "pausa" if type(error).__name__ == "GraphInterrupt" else "error"
        self._cerrar(run_id, estado, detalle=f"{type(error).__name__}: {str(error)[:200]}")

    # --- herramientas -------------------------------------------------------------------------------
    def on_tool_start(self, serialized, input_str, *, run_id, **kwargs):
        self._abrir(run_id, "herramienta", kwargs.get("name") or (serialized or {}).get("name", "?"))

    def on_tool_end(self, output, *, run_id, **kwargs):
        contenido = getattr(output, "content", output)
        estado, detalle = "ok", None
        if isinstance(contenido, dict) and contenido.get("ok") is False:
            estado, detalle = "fallo", contenido.get("motivo") or contenido.get("error")
        self._cerrar(run_id, estado, detalle=detalle)

    def on_tool_error(self, error, *, run_id, **kwargs):
        self._cerrar(run_id, "error", detalle=f"{type(error).__name__}: {str(error)[:200]}")

    # --- LLM ----------------------------------------------------------------------------------------
    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        modelo = ((kwargs.get("metadata") or {}).get("ls_model_name") or (serialized or {}).get("name", "llm"))
        self._abrir(run_id, "llm", modelo)

    def on_llm_start(self, serialized, prompts, *, run_id, **kwargs):
        self._abrir(run_id, "llm", (serialized or {}).get("name", "llm"))

    def on_llm_end(self, response, *, run_id, **kwargs):
        uso = (getattr(response, "llm_output", None) or {}).get("token_usage") or {}
        self._cerrar(run_id, "ok", tokens_entrada=uso.get("prompt_tokens"), tokens_salida=uso.get("completion_tokens"))

    def on_llm_error(self, error, *, run_id, **kwargs):
        self._cerrar(run_id, "error", detalle=f"{type(error).__name__}: {str(error)[:200]}")


def leer_log(ruta: str | Path):
    """Carga el log JSONL como DataFrame (una fila por evento)."""
    import pandas as pd

    ruta = Path(ruta)
    if not ruta.exists():
        return pd.DataFrame()
    return pd.read_json(ruta, lines=True)
