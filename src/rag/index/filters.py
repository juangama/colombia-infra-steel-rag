"""Filtros de politica compartidos por la busqueda vectorial y la lexica.

La misma `RetrievalQuery` produce un `where` de Chroma y un predicado Python equivalente,
para que ambas ramas del retriever hibrido apliquen exactamente las mismas reglas.
"""

from __future__ import annotations

from typing import Any, Callable

from src.extraction.text_utils import normalize_text
from src.rag.schemas import RetrievalQuery


def build_where(query: RetrievalQuery) -> dict[str, Any] | None:
    """Filtro `where` de Chroma: estado aprobado (si aplica) y nivel <= nivel_maximo.

    Chroma exige `$and` cuando hay mas de una condicion.
    """
    conds: list[dict[str, Any]] = []
    if query.solo_aprobados:
        conds.append({"estado_auditoria": {"$eq": "aprobado"}})
    conds.append({"nivel_verificacion": {"$lte": int(query.nivel_maximo)}})
    if not conds:
        return None
    if len(conds) == 1:
        return conds[0]
    return {"$and": conds}


def matches_tag(campo: str | None, valor: str | None) -> bool:
    """True si `valor` coincide (sin tildes ni mayusculas) con algun elemento de `campo` ('A|B')."""
    if not valor:
        return True
    objetivo = normalize_text(valor)
    return any(normalize_text(x) == objetivo for x in (campo or "").split("|") if x.strip())


def matches_policy(query: RetrievalQuery, meta: dict[str, Any]) -> bool:
    """Equivalente Python de `build_where` (solo reglas de politica: estado y nivel)."""
    if query.solo_aprobados and meta.get("estado_auditoria") != "aprobado":
        return False
    try:
        nivel = int(meta.get("nivel_verificacion", 99))
    except (TypeError, ValueError):
        return False
    return nivel <= int(query.nivel_maximo)


def matches_entity_region(query: RetrievalQuery, meta: dict[str, Any]) -> bool:
    """Postfiltro por entidad y region contra los campos separados por '|'."""
    return matches_tag(meta.get("entidades_mencionadas"), query.entidad) and matches_tag(
        meta.get("regiones"), query.region
    )


def make_predicate(query: RetrievalQuery, incluir_entidad_region: bool = True) -> Callable[[dict[str, Any]], bool]:
    """Predicado sobre metadatos planos para el indice lexico."""

    def _pred(meta: dict[str, Any]) -> bool:
        if not matches_policy(query, meta):
            return False
        return matches_entity_region(query, meta) if incluir_entidad_region else True

    return _pred
