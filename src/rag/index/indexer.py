"""Construccion idempotente del indice hibrido (Chroma + BM25) y su manifest.

Estructura de `persist_dir`:
    chroma.sqlite3 ...   coleccion Chroma por embedder
    bm25.json            indice lexico
    manifest.json        embedder, dim, conteo, doc_ids, fecha
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from pydantic import BaseModel

from src.common.paths import resolve
from src.rag.index.lexical import BM25Index
from src.rag.index.vector_store import ChromaVectorStore
from src.rag.interfaces import Embedder
from src.rag.schemas import Chunk

BM25_FILENAME = "bm25.json"
MANIFEST_FILENAME = "manifest.json"
MANIFEST_VERSION = 1


class IndexNotFoundError(FileNotFoundError):
    """El indice no existe en el directorio indicado."""


class IndexMismatchError(RuntimeError):
    """El embedder no coincide con el usado para construir el indice."""


class IndexStats(BaseModel):
    persist_dir: str
    embedder: str
    dim: int
    chunks_recibidos: int
    chunks_indexados: int
    docs_actualizados: list[str]
    total_chunks: int
    total_docs: int


def default_persist_dir() -> Path:
    """Directorio del indice: env CHROMA_DB_PATH (relativo a la raiz del proyecto)."""
    return resolve(os.getenv("CHROMA_DB_PATH", "data/processed/chroma_db"))


def load_manifest(persist_dir: str | Path) -> dict[str, Any] | None:
    p = Path(persist_dir) / MANIFEST_FILENAME
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def check_manifest(manifest: dict[str, Any], embedder: Embedder) -> None:
    """Lanza IndexMismatchError si el embedder difiere del registrado en el manifest."""
    if manifest.get("embedder") != embedder.name or int(manifest.get("dim", -1)) != int(embedder.dim):
        raise IndexMismatchError(
            f"El indice fue construido con el embedder '{manifest.get('embedder')}' (dim={manifest.get('dim')}), "
            f"pero se esta usando '{embedder.name}' (dim={embedder.dim}). Los vectores no son comparables: "
            "hay que reindexar el corpus con build_index(..., rebuild=True) usando el nuevo embedder, "
            "o usar el mismo embedder (variable RAG_EMBEDDER)."
        )


def _write_manifest(persist_dir: Path, embedder: Embedder, bm25: BM25Index, total: int) -> None:
    data = {
        "version": MANIFEST_VERSION,
        "embedder": embedder.name,
        "dim": int(embedder.dim),
        "n_chunks": total,
        "doc_ids": bm25.doc_ids(),
        "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "bm25": BM25_FILENAME,
    }
    p = persist_dir / MANIFEST_FILENAME
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def build_index(
    chunks: Iterable[Chunk],
    embedder: Embedder,
    persist_dir: str | Path | None = None,
    rebuild: bool = False,
) -> IndexStats:
    """Indexa `chunks` en Chroma y BM25 de forma idempotente.

    Para cada doc_id presente en `chunks` se borran primero sus chunks previos (en ambos indices),
    de modo que reindexar un documento no duplica ni deja chunks huerfanos. Los documentos que no
    vienen en `chunks` se conservan. Se indexan todos los estados de auditoria: el filtro por
    `aprobado` se aplica al recuperar.

    `rebuild=True` descarta el indice existente (necesario al cambiar de embedder).
    """
    pdir = Path(persist_dir) if persist_dir is not None else default_persist_dir()
    pdir.mkdir(parents=True, exist_ok=True)

    manifest = load_manifest(pdir)
    bm25_path = pdir / BM25_FILENAME
    if manifest is not None and not rebuild:
        check_manifest(manifest, embedder)

    if rebuild and manifest is not None and manifest.get("embedder") not in (None, embedder.name):
        # Eliminar la coleccion del embedder anterior para no dejar datos obsoletos.
        try:
            ChromaVectorStore(pdir, str(manifest["embedder"]), create=False).drop()
        except FileNotFoundError:
            pass
    store = ChromaVectorStore(pdir, embedder.name)
    if rebuild:
        store.reset()
    bm25 = BM25Index.load(bm25_path) if (bm25_path.exists() and not rebuild) else BM25Index()

    # Deduplicar por chunk_id conservando el orden.
    unicos: dict[str, Chunk] = {}
    for ch in chunks:
        unicos.setdefault(ch.chunk_id, ch)
    lista = list(unicos.values())
    doc_ids = sorted({c.doc_id for c in lista})

    for doc_id in doc_ids:
        store.delete_doc(doc_id)
        bm25.remove_doc(doc_id)

    if lista:
        vectores = embedder.embed_documents([c.texto for c in lista])
        for v in vectores[:1]:
            if len(v) != embedder.dim:
                raise ValueError(f"El embedder '{embedder.name}' devolvio dim {len(v)} != {embedder.dim}")
        store.upsert(lista, vectores)
        bm25.add(lista)

    bm25.save(bm25_path)
    total = store.count()
    _write_manifest(pdir, embedder, bm25, total)

    return IndexStats(
        persist_dir=str(pdir),
        embedder=embedder.name,
        dim=int(embedder.dim),
        chunks_recibidos=len(lista),
        chunks_indexados=len(lista),
        docs_actualizados=doc_ids,
        total_chunks=total,
        total_docs=len(bm25.doc_ids()),
    )
