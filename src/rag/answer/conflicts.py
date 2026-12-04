"""Deteccion conservadora de conflictos de cifras entre niveles de verificacion.

Regla de negocio: una cifra de nivel 3 (prensa) nunca sobrescribe una de nivel 1; ante una
diferencia, prevalece el nivel mas confiable (numero de nivel menor).

Heuristica (preferimos NO alertar antes que alertar falsos conflictos):
- Solo se comparan montos COP de evidencias de DISTINTO nivel.
- Dos montos se consideran "sobre lo mismo" si las oraciones que los contienen comparten al
  menos `min_terminos` terminos significativos, o comparten una entidad de
  `entidades_mencionadas` y al menos un termino significativo.
- Si el documento mas confiable contiene algun monto relacionado que coincide (dentro del
  umbral) con el del menos confiable, no hay conflicto.
- Montos que difieren mas de `max_ratio` veces se asumen conceptos distintos (ej. costo total
  vs. un tramo) y no se alertan.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.extraction.text_utils import normalize_text
from src.rag.answer.numbers import Cifra, cop_amounts, formatear_cop
from src.rag.schemas import RetrievedChunk

STOPWORDS: frozenset[str] = frozenset(
    """
    a al ante con contra de del desde durante e el ella ellas ellos en entre era es esa ese eso
    esta este esto fue fueron ha han hasta la las le les lo los mas muy no o para pero por que
    se segun sera ser si sin sobre su sus tambien tiene tienen un una uno unos unas y ya cual
    cuales como donde cuando sido son hay habra seran estan otro otra otros otras dicho dijo
    afirmo indico anuncio aseguro senalo explico total valor monto costo costos inversion
    inversiones recursos presupuesto pesos peso millones millon billones billon mil cop usd
    dolares ano anos proyecto proyectos programa obra obras nacion nacional gobierno colombia
    pais cifra cifras asciende alcanza alcanzara aproximadamente cerca estimado estimada
    """.split()
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_ORACION_RE = re.compile(r"(?<=[.;!?])\s+|\n+")


def terminos_significativos(texto: str) -> set[str]:
    """Tokens normalizados (sin tildes), de 3+ letras, sin stopwords ni numeros."""
    return {
        t
        for t in _TOKEN_RE.findall(normalize_text(texto))
        if len(t) >= 3 and not t.isdigit() and t not in STOPWORDS
    }


def _oracion_de(texto: str, inicio: int, fin: int, max_chars: int = 160) -> str:
    """Oracion que contiene la cifra, recortada a `max_chars` a cada lado."""
    ini = 0
    for m in _ORACION_RE.finditer(texto):
        if m.end() <= inicio:
            ini = m.end()
        elif m.start() >= fin:
            return texto[max(ini, inicio - max_chars): min(m.start(), fin + max_chars)]
    return texto[max(ini, inicio - max_chars): fin + max_chars]


@dataclass(frozen=True)
class _MontoContexto:
    cifra: Cifra
    terminos: frozenset[str]
    entidades: frozenset[str]
    doc_id: str
    nivel: int


def _montos(ev: RetrievedChunk) -> list[_MontoContexto]:
    ch = ev.chunk
    entidades = frozenset(normalize_text(e) for e in ch.metadata.entidades_mencionadas if e.strip())
    out = []
    for c in cop_amounts(ch.texto):
        ventana = _oracion_de(ch.texto, c.inicio, c.fin)
        out.append(
            _MontoContexto(c, frozenset(terminos_significativos(ventana)), entidades, ch.doc_id,
                           int(ch.metadata.nivel_verificacion))
        )
    return out


def _relacionados(a: _MontoContexto, b: _MontoContexto, min_terminos: int) -> set[str] | None:
    comunes = a.terminos & b.terminos
    if len(comunes) >= min_terminos:
        return set(comunes)
    if comunes and (a.entidades & b.entidades):
        return set(comunes) | set(a.entidades & b.entidades)
    return None


def _difiere(a: float, b: float) -> float:
    return abs(a - b) / max(abs(a), abs(b), 1e-9)


def detect_conflicts(
    evidencias: list[RetrievedChunk],
    umbral: float = 0.10,
    min_terminos: int = 2,
    max_ratio: float = 3.0,
) -> list[str]:
    """Alertas legibles de montos COP contradictorios entre evidencias de distinto nivel."""
    montos = [m for ev in evidencias for m in _montos(ev)]
    alertas: list[str] = []
    vistos: set[tuple] = set()
    for bajo in montos:  # evidencia menos confiable
        candidatos = [
            (alto, rel)
            for alto in montos
            if alto.nivel < bajo.nivel and (rel := _relacionados(alto, bajo, min_terminos)) is not None
        ]
        if not candidatos:
            continue
        # Si el doc mas confiable trae una cifra relacionada consistente, no hay conflicto.
        if any(_difiere(alto.cifra.valor, bajo.cifra.valor) <= umbral for alto, _ in candidatos):
            continue
        plausibles = [
            (alto, rel)
            for alto, rel in candidatos
            if max(alto.cifra.valor, bajo.cifra.valor) <= max_ratio * max(min(alto.cifra.valor, bajo.cifra.valor), 1e-9)
        ]
        if not plausibles:
            continue
        alto, rel = min(plausibles, key=lambda p: (p[0].nivel, _difiere(p[0].cifra.valor, bajo.cifra.valor)))
        clave = (alto.doc_id, alto.cifra.texto, bajo.doc_id, bajo.cifra.texto)
        if clave in vistos:
            continue
        vistos.add(clave)
        prevalece = (
            "Prevalece la cifra de Nivel 1 (oficial); la de nivel inferior no la sobrescribe."
            if alto.nivel == 1
            else f"Prevalece la cifra de Nivel {alto.nivel} por ser la fuente mas confiable."
        )
        alertas.append(
            f"conflicto_entre_niveles: sobre '{' '.join(sorted(rel)[:5])}', "
            f"Nivel {alto.nivel} [{alto.doc_id}] reporta '{alto.cifra.texto}' ({formatear_cop(alto.cifra.valor)}) "
            f"y Nivel {bajo.nivel} [{bajo.doc_id}] reporta '{bajo.cifra.texto}' ({formatear_cop(bajo.cifra.valor)}); "
            f"diferencia {_difiere(alto.cifra.valor, bajo.cifra.valor):.0%}. {prevalece}"
        )
    return alertas
