"""Corpus del Flujo A: carga, gobernanza y chunking de documentos verificados.

Uso tipico:
    docs, report = load_corpus(DATA_DIR / "raw_verified_docs")
    chunks = build_chunks(docs)  # solo documentos indexables
"""

from __future__ import annotations

from pathlib import Path

from src.rag.corpus.catalog import load_catalog_csv, sync_catalog
from src.rag.corpus.chunker import chunk_document
from src.rag.corpus.governance import (
    Rechazo,
    ValidationReport,
    validate_corpus,
    validate_document,
)
from src.rag.corpus.loader import CorpusError, iter_document_paths, load_document
from src.rag.policy import FuentesPolicy, load_policy
from src.rag.schemas import Chunk, SourceDocument

__all__ = [
    "CorpusError",
    "Rechazo",
    "ValidationReport",
    "build_chunks",
    "chunk_document",
    "iter_document_paths",
    "load_catalog_csv",
    "load_corpus",
    "load_document",
    "sync_catalog",
    "validate_corpus",
    "validate_document",
]


def _cargar_todos(root: Path) -> tuple[list[SourceDocument], list[Rechazo]]:
    docs: list[SourceDocument] = []
    errores: list[Rechazo] = []
    for path in iter_document_paths(root):
        try:
            docs.append(load_document(path))
        except CorpusError as exc:
            errores.append(Rechazo(str(path), None, (f"error_carga:{exc}",)))
    return docs, errores


def load_corpus(
    root: Path, policy: FuentesPolicy | None = None
) -> tuple[list[SourceDocument], ValidationReport]:
    """Carga recursivamente `root` y aplica la gobernanza.

    Devuelve (documentos indexables, reporte). Los archivos con metadatos invalidos no
    detienen la carga: quedan en `report.rechazados` con motivo 'error_carga:...'.
    """
    policy = policy or load_policy()
    docs, errores = _cargar_todos(Path(root))
    report = validate_corpus(docs, policy, errores)
    return list(report.indexables), report


def build_chunks(docs: list[SourceDocument], max_chars: int = 1200, overlap_chars: int = 150) -> list[Chunk]:
    """Chunks de todos los documentos, en el orden recibido."""
    return [c for d in docs for c in chunk_document(d, max_chars=max_chars, overlap_chars=overlap_chars)]
