"""Normalización de texto en español (dominio).

La usan la percepción del mensaje, la detección de documentos, la búsqueda por palabras y la
validación de respuestas. Está en el dominio porque define cómo se "lee" un texto del vecino.
"""
import difflib
import re
import unicodedata


def normalizar(texto: str) -> str:
    """Minúsculas y sin tildes: "Circulación" y "circulacion" quedan iguales."""
    texto = unicodedata.normalize("NFD", texto.lower())
    return "".join(c for c in texto if unicodedata.category(c) != "Mn")


STOPWORDS = set("""a al algo como con cual cuales cuando de del donde el ella en entre es esa ese esta este
estos fue ha han hasta hay la las le les lo los mas me mi mis muy no nos o para pero por que se si sin sobre
su sus tambien te tengo tiene un una uno unos y ya yo quiero necesito puedo debo cuanto cuanta""".split())


def tokenizar(texto: str) -> list[str]:
    """Tokens para la búsqueda por palabras: sin tildes, sin palabras vacías y con un recorte simple
    a 6 letras ("renovacion" y "renovar" comparten "renova")."""
    palabras = re.findall(r"[a-z0-9]+", normalizar(texto))
    return [p[:6] for p in palabras if p not in STOPWORDS and len(p) > 1]


def corregir_tipeo(texto_n: str, vocabulario: set[str], corte: float = 0.8) -> str:
    """Corrige errores de tipeo frecuentes ("perimso" -> "permiso", "recalmo" -> "reclamo") en un texto ya
    normalizado, usando solo el vocabulario del dominio (trámites, verbos y nombres de documentos).

    Agregada en la EP3: la observabilidad mostró que con errores de tipeo la precisión de decisión caía
    del 100 % al 72,7 % porque las reglas no reconocían el trámite o los documentos. Solo se corrigen
    palabras de 5 o más letras que no están en el vocabulario ni son palabras vacías; los números,
    folios y RUT no se tocan. Es determinista y no gasta llamadas al LLM.
    """
    def reemplazar(m: re.Match) -> str:
        palabra = m.group(0)
        if len(palabra) < 5 or palabra in vocabulario or palabra in STOPWORDS:
            return palabra
        cercana = difflib.get_close_matches(palabra, vocabulario, n=1, cutoff=corte)
        return cercana[0] if cercana else palabra

    return re.sub(r"(?<![\w-])[a-z]+(?![\w-])", reemplazar, texto_n)


def vocabulario_de(*fuentes: str) -> set[str]:
    """Palabras de 5+ letras presentes en patrones o textos del dominio (sin tildes)."""
    return {w for f in fuentes for w in re.findall(r"[a-z]{5,}", normalizar(f))}
