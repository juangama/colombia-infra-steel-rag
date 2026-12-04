"""Utilidades de normalizacion de texto y numeros para presupuestos colombianos."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

_SPACES = re.compile(r"\s+")
_AROUND_EQUALS = re.compile(r"\s*=\s*")


def normalize_text(value: Any) -> str:
    """Minusculas, sin tildes, espacios colapsados y 'fy = 420' -> 'fy=420'."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = _SPACES.sub(" ", text.lower()).strip()
    return _AROUND_EQUALS.sub("=", text)


def normalize_header(value: Any) -> str:
    """Normaliza un encabezado de columna: sin ':' final ni puntos/espacios sobrantes."""
    return normalize_text(value).strip(" :.-_")


_THOUSANDS_DOT = re.compile(r"^\d{1,3}(\.\d{3})+$")
_THOUSANDS_COMMA = re.compile(r"^\d{1,3}(,\d{3})+$")


def parse_number(value: Any) -> tuple[float | None, bool]:
    """Convierte una celda a float.

    Devuelve (numero, ambiguo). `ambiguo` es True cuando el texto admite dos lecturas
    (ej. '1.500' puede ser 1500 en formato colombiano o 1.5 en formato anglosajon).
    Las celdas ya numericas de Excel nunca son ambiguas.
    """
    if value is None or isinstance(value, bool):
        return None, False
    if isinstance(value, (int, float)):
        return float(value), False

    text = str(value).strip().replace("$", "").replace("COP", "").replace(" ", "")
    text = text.replace(" ", "")
    if not text or not re.search(r"\d", text):
        return None, False
    negative = text.startswith("-") or (text.startswith("(") and text.endswith(")"))
    text = text.strip("-()")

    ambiguous = False
    if "." in text and "," in text:
        # El ultimo separador que aparece es el decimal.
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        if _THOUSANDS_COMMA.match(text):
            ambiguous = text.count(",") == 1
            text = text.replace(",", "")
        else:
            text = text.replace(",", ".")
    elif "." in text and _THOUSANDS_DOT.match(text):
        ambiguous = text.count(".") == 1
        text = text.replace(".", "")

    try:
        number = float(text)
    except ValueError:
        return None, False
    return (-number if negative else number), ambiguous
