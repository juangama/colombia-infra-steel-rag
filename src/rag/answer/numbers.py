"""Extraccion y normalizacion de cifras en espanol colombiano.

Convenciones:
- Billon = 10^12 (escala larga, uso colombiano); "mil millones" = 10^9.
- Separador de miles: punto ("650.399.558.495"); separador decimal: coma ("4,8").
- "$" y "COP" se leen como pesos colombianos; "US$"/"USD"/"dolares" se marcan como USD
  y NUNCA se convierten.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

TipoCifra = Literal["monto", "porcentaje", "anio"]

ESCALAS: dict[str, float] = {
    "billon": 1e12,
    "billones": 1e12,
    "mil millones": 1e9,
    "miles de millones": 1e9,
    "millon": 1e6,
    "millones": 1e6,
    "mil": 1e3,
}


@dataclass(frozen=True)
class Cifra:
    """Cifra encontrada en un texto.

    `valor` esta en unidades de `moneda` (COP o USD) para montos, en puntos porcentuales para
    porcentajes y es el ano para anios. `resolucion` es la unidad del ultimo digito escrito
    (ej. "4,8 billones" -> 1e11) y sirve para tolerar redondeos al comparar.
    """

    texto: str
    valor: float
    tipo: TipoCifra
    moneda: str | None
    inicio: int
    fin: int
    resolucion: float = 1.0
    ambigua: bool = False


_NUM = r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d{1,3}(?:,\d{3}){2,}(?:\.\d+)?|\d+(?:[.,]\d+)?"
_MONEDA = r"(?P<moneda>US\s?\$|U\$S|USD|COP|COL\$|\$)"
_ESCALA = r"(?P<escala>billones|bill[oó]n|miles\s+de\s+millones|mil\s+millones|millones|mill[oó]n|mil)"
_SUFIJO = r"(?P<sufijo>pesos(?:\s+colombianos)?|d[oó]lares)"

_MONTO_RE = re.compile(
    rf"(?<![\w.,$])(?:{_MONEDA}\s*)?(?P<num>{_NUM})(?!\d)"
    rf"(?:\s+{_ESCALA}\b)?(?:\s+de\s+{_SUFIJO}\b)?",
    re.IGNORECASE,
)
# "2 millones de toneladas": la escala va seguida de un sustantivo no monetario.
_DE_OTRA_COSA_RE = re.compile(r"\s+de\s+(?!pesos|d[oó]lares)[a-záéíóúñ]+", re.IGNORECASE)
_PORCENTAJE_RE = re.compile(r"(?<![\w.,])(?P<num>\d+(?:[.,]\d+)?)\s*(?:%|por\s*ciento\b)", re.IGNORECASE)
_ANIO_RE = re.compile(r"(?<![\w.,$])(?:19[5-9]\d|20\d\d)(?![\w]|[.,]\d)")


def parse_numero_es(texto: str) -> tuple[float, int, bool]:
    """Convierte '650.399.558.495', '4,8', '4.8', '1.200' a float.

    Devuelve (valor, decimales_escritos, ambiguo). Reglas: con ambos separadores el ultimo es
    decimal; varios grupos '.ddd' son miles; un solo '.ddd' se lee como miles (uso colombiano,
    ambiguo); una sola coma es decimal (ambigua si le siguen exactamente 3 digitos).
    """
    t = texto.strip()
    ambiguo = False
    if "." in t and "," in t:
        if t.rfind(",") > t.rfind("."):
            t = t.replace(".", "").replace(",", ".")
        else:
            t = t.replace(",", "")
    elif "," in t:
        if t.count(",") > 1:
            t = t.replace(",", "")
        else:
            ambiguo = len(t.split(",")[1]) == 3
            t = t.replace(",", ".")
    elif "." in t:
        if t.count(".") > 1 or re.fullmatch(r"\d{1,3}\.\d{3}", t):
            ambiguo = t.count(".") == 1
            t = t.replace(".", "")
    decimales = len(t.split(".")[1]) if "." in t else 0
    return float(t), decimales, ambiguo


def _moneda_de(prefijo: str | None, sufijo: str | None) -> str | None:
    if prefijo:
        p = prefijo.upper().replace(" ", "")
        return "USD" if p in {"US$", "U$S", "USD"} else "COP"
    if sufijo:
        return "USD" if sufijo.lower().startswith("d") else "COP"
    return None


def extract_amounts(texto: str) -> list[Cifra]:
    """Montos monetarios. Un numero cuenta como monto si tiene moneda ($, COP, US$, 'de pesos')
    o una escala grande (millones, mil millones, billones); 'mil' solo cuenta con moneda.
    Sin moneda explicita se asume COP.
    """
    out: list[Cifra] = []
    for m in _MONTO_RE.finditer(texto):
        escala_txt = (m.group("escala") or "").lower()
        escala_key = re.sub(r"\s+", " ", escala_txt).replace("ó", "o")
        moneda = _moneda_de(m.group("moneda"), m.group("sufijo"))
        if moneda is None:
            if escala_key in ("", "mil"):
                continue
            if m.group("sufijo") is None and _DE_OTRA_COSA_RE.match(texto, m.end()):
                continue  # "50 millones de habitantes"
            moneda = "COP"
        try:
            base, decimales, ambigua = parse_numero_es(m.group("num"))
        except ValueError:
            continue
        escala = ESCALAS.get(escala_key, 1.0)
        out.append(
            Cifra(
                texto=m.group(0).strip(),
                valor=base * escala,
                tipo="monto",
                moneda=moneda,
                inicio=m.start(),
                fin=m.end(),
                resolucion=escala * 10.0 ** (-decimales),
                ambigua=ambigua,
            )
        )
    return out


def extract_percentages(texto: str) -> list[Cifra]:
    """Porcentajes: '12,5%', '3 por ciento'."""
    out = []
    for m in _PORCENTAJE_RE.finditer(texto):
        # En porcentajes el punto siempre es decimal ("12.5%").
        valor, decimales, _ = parse_numero_es(m.group("num").replace(".", ","))
        out.append(Cifra(m.group(0), valor, "porcentaje", None, m.start(), m.end(), 10.0 ** (-decimales)))
    return out


def extract_years(texto: str, excluir: list[Cifra] | None = None) -> list[Cifra]:
    """Anos 1950-2099 que no formen parte de un monto o porcentaje ya extraido."""
    excluir = excluir if excluir is not None else extract_amounts(texto) + extract_percentages(texto)
    out = []
    for m in _ANIO_RE.finditer(texto):
        if any(c.inicio <= m.start() < c.fin for c in excluir):
            continue
        out.append(Cifra(m.group(0), float(m.group(0)), "anio", None, m.start(), m.end()))
    return out


def extract_figures(texto: str) -> list[Cifra]:
    """Montos, porcentajes y anos ordenados por posicion."""
    montos = extract_amounts(texto)
    pct = [p for p in extract_percentages(texto) if not any(c.inicio <= p.inicio < c.fin for c in montos)]
    anios = extract_years(texto, montos + pct)
    return sorted(montos + pct + anios, key=lambda c: c.inicio)


def cop_amounts(texto: str) -> list[Cifra]:
    """Solo montos en pesos colombianos."""
    return [c for c in extract_amounts(texto) if c.moneda == "COP"]


def valores_coinciden(a: Cifra, b: Cifra, tolerancia_rel: float = 0.01) -> bool:
    """True si dos montos de la misma moneda son la misma cifra salvo redondeo.

    Tolera media unidad del digito menos significativo de la cifra menos precisa
    (ej. '4,8 billones' ~ '$ 4.812.000.000.000') mas `tolerancia_rel` relativo.
    """
    if a.moneda != b.moneda:
        return False
    margen = max(a.resolucion, b.resolucion) / 2 + tolerancia_rel * max(abs(a.valor), abs(b.valor))
    return abs(a.valor - b.valor) <= margen + 1e-9


def formatear_cop(valor: float) -> str:
    """Formato legible: '$4,8 billones', '$350 mil millones', '$1.200 millones'."""
    for escala, nombre in ((1e12, "billones"), (1e9, "mil millones"), (1e6, "millones")):
        if abs(valor) >= escala:
            n = valor / escala
            s = f"{n:,.2f}".rstrip("0").rstrip(".")
            s = s.replace(",", "_").replace(".", ",").replace("_", ".")
            return f"${s} {nombre}"
    return f"${valor:,.0f}".replace(",", ".")
