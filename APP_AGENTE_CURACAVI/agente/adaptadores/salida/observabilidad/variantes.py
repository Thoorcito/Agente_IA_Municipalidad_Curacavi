"""Variabilidad de datos (EP3): reescribe los mensajes de los escenarios como los escribiría un vecino real.

Cada variante conserva el SIGNIFICADO del mensaje, por lo que la decisión esperada no cambia. Si el
agente decide distinto, es una falla de robustez (precisión) o de consistencia que el log deja a la vista.
Todas son deterministas (semilla fija por escenario) para que la medición sea repetible.
"""
import os
import random
import re
import unicodedata

# Semilla adicional para validar con errores de tipeo NUEVOS (no vistos al diseñar la corrección).
SEMILLA_EXTRA = os.getenv("OBS_SEMILLA", "")

RUIDO_INICIO = "Hola, buenas tardes, disculpe la molestia, le escribo porque "
RUIDO_FIN = " Muchas gracias de antemano, quedo atento."

ESTILO_CHAT = [
    (r"\bque\b", "q"), (r"\bpor favor\b", "xfa"), (r"\bporque\b", "xq"), (r"\bquiero\b", "kiero"),
    (r"\bpara\b", "pa"), (r"\bestá\b", "esta"), (r"\btambién\b", "tb"), (r"\bdocumentos\b", "docs"),
]


def sin_tildes(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")


def errores_tipeo(texto: str, semilla: str, prob: float = 0.25) -> str:
    """Intercambia dos letras internas en ~25 % de las palabras de 5+ letras (sin tocar folios ni números)."""
    rnd = random.Random(semilla)

    def alterar(m: re.Match) -> str:
        p = m.group(0)
        if len(p) < 5 or any(ch.isdigit() for ch in p) or rnd.random() > prob:
            return p
        i = rnd.randint(1, len(p) - 3)
        return p[:i] + p[i + 1] + p[i] + p[i + 2:]

    return re.sub(r"[^\W\d_]+", alterar, texto)


def estilo_chat(texto: str) -> str:
    t = texto.lower()
    for patron, reemplazo in ESTILO_CHAT:
        t = re.sub(patron, reemplazo, t)
    return t.replace("¿", "").replace("¡", "")


def _minuscula_inicial(texto: str) -> str:
    return texto[:1].lower() + texto[1:] if texto else texto


VARIANTES = {
    "original": lambda t, s: t,
    "sin_tildes": lambda t, s: sin_tildes(t),
    "mayusculas": lambda t, s: t.upper(),
    "ruido_cortesia": lambda t, s: RUIDO_INICIO + _minuscula_inicial(t) + RUIDO_FIN,
    "errores_tipeo": lambda t, s: errores_tipeo(t, s + SEMILLA_EXTRA),
    "errores_tipeo_fuerte": lambda t, s: errores_tipeo(t, s + SEMILLA_EXTRA + "-f", prob=0.4),
    "estilo_chat": lambda t, s: estilo_chat(t),
}


def aplicar(escenario: dict, variante: str) -> dict:
    """Devuelve una copia del escenario con todos sus turnos reescritos según la variante."""
    f = VARIANTES[variante]
    turnos = [{**t, "texto": f(t["texto"], f"{escenario['id']}-{i}")} for i, t in enumerate(escenario["turnos"])]
    return {**escenario, "turnos": turnos}
