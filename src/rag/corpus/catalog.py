"""Catalogo de fuentes verificadas: lectura del CSV plantilla y upsert en DuckDB."""

from __future__ import annotations

import csv
from collections.abc import Iterable
from pathlib import Path

import duckdb

from src.common.paths import DATA_DIR
from src.db.init_duckdb import init_database
from src.rag.corpus.loader import CorpusError, build_metadata
from src.rag.schemas import DocumentMetadata, SourceDocument

CATALOGO_CSV = DATA_DIR / "templates" / "00_catalogo_fuentes_verificadas.csv"
TABLA_CATALOGO = "catalogo_fuentes_verificadas"
COLUMNAS_TABLA = (
    "doc_id", "titulo", "entidad_emisora", "nivel_verificacion", "categoria_fuente", "tipo_documento",
    "entidades_cubiertas", "fecha_publicacion", "fecha_ingesta", "url_oficial", "estado_auditoria",
    "observaciones", "regiones",
)
_RENOMBRES_CSV = {"entidades_cubiertas": "entidades_mencionadas"}


def _fila_a_dict(fila: dict[str, str | None]) -> dict[str, object]:
    """Limpia una fila del CSV: celdas vacias -> None y renombra columnas al esquema."""
    datos: dict[str, object] = {}
    for clave, valor in fila.items():
        if clave is None:
            continue
        clave = clave.strip()
        texto = (valor or "").strip()
        datos[_RENOMBRES_CSV.get(clave, clave)] = texto or None
    if datos.get("entidades_mencionadas") is None:
        datos["entidades_mencionadas"] = []
    return datos


def load_catalog_csv(path: Path = CATALOGO_CSV) -> list[DocumentMetadata]:
    """Lee el catalogo CSV (utf-8 con o sin BOM; listas separadas por '|')."""
    path = Path(path)
    if not path.exists():
        raise CorpusError(f"{path}: no existe el catalogo")
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        filas = list(csv.DictReader(f))
    return [build_metadata(_fila_a_dict(fila), f"{path}:fila {i}") for i, fila in enumerate(filas, start=2)]


def _a_fila_db(m: DocumentMetadata) -> tuple[object, ...]:
    return (
        m.doc_id, m.titulo, m.entidad_emisora, int(m.nivel_verificacion), m.categoria_fuente,
        m.tipo_documento, "|".join(m.entidades_mencionadas), m.fecha_publicacion, m.fecha_ingesta,
        str(m.url_oficial), m.estado_auditoria, m.observaciones, "|".join(m.regiones),
    )


def _como_metadata(items: Iterable[DocumentMetadata | SourceDocument]) -> list[DocumentMetadata]:
    return [i.metadata if isinstance(i, SourceDocument) else i for i in items]


def sync_catalog(docs_metadata: Iterable[DocumentMetadata | SourceDocument], db_path: Path) -> int:
    """Upsert (por doc_id) en la tabla del catalogo. Devuelve el numero de filas escritas."""
    filas = [_a_fila_db(m) for m in _como_metadata(docs_metadata)]
    init_database(Path(db_path), verbose=False)
    if not filas:
        return 0
    marcadores = ", ".join("?" for _ in COLUMNAS_TABLA)
    sql = f"INSERT OR REPLACE INTO {TABLA_CATALOGO} ({', '.join(COLUMNAS_TABLA)}) VALUES ({marcadores})"
    with duckdb.connect(str(db_path)) as con:
        con.executemany(sql, filas)
    return len(filas)
