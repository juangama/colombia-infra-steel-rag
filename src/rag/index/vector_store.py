"""Envoltorio minimo sobre ChromaDB (PersistentClient).

Nunca usa la funcion de embedding por defecto de Chroma (descargaria un modelo de internet):
la coleccion se crea con `embedding_function=None` y siempre se pasan `embeddings=` explicitos.
Hay una coleccion por embedder (las dimensiones difieren entre proveedores).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from src.rag.index.filters import build_where  # re-export: filtro de politica para Chroma
from src.rag.schemas import Chunk, DocumentMetadata

__all__ = ["ChromaVectorStore", "VectorHit", "build_where", "collection_name_for", "chunk_from_record"]

META_JSON_KEY = "metadata_json"


def collection_name_for(embedder_name: str) -> str:
    """Nombre de coleccion valido para Chroma (3-63 chars, [a-zA-Z0-9._-], extremos alfanumericos)."""
    base = re.sub(r"[^a-zA-Z0-9._-]+", "-", f"flujo_a-{embedder_name}").strip("._-")
    base = base[:63].rstrip("._-")
    return base if len(base) >= 3 else f"{base}xxx"[:3]


def chunk_from_record(document: str, meta: dict[str, Any]) -> Chunk:
    """Reconstruye un `Chunk` desde el documento y los metadatos guardados en el indice."""
    md = DocumentMetadata.model_validate_json(meta[META_JSON_KEY])
    return Chunk(
        doc_id=str(meta["doc_id"]),
        posicion=int(meta["posicion"]),
        texto=document,
        seccion=str(meta.get("seccion", "")),
        metadata=md,
    )


def record_metadata(chunk: Chunk) -> dict[str, str | int | float | bool]:
    """Metadatos planos para Chroma + el JSON completo del DocumentMetadata (para reconstruir)."""
    meta = chunk.store_metadata()
    meta[META_JSON_KEY] = chunk.metadata.model_dump_json()
    return meta


@dataclass(frozen=True)
class VectorHit:
    chunk_id: str
    score: float  # similitud coseno (1 - distancia)
    document: str
    metadata: dict[str, Any]


class ChromaVectorStore:
    def __init__(self, persist_dir: str | Path, embedder_name: str, create: bool = True) -> None:
        import chromadb
        from chromadb.config import Settings

        self.persist_dir = Path(persist_dir)
        self.persist_dir.mkdir(parents=True, exist_ok=True)
        self.collection_name = collection_name_for(embedder_name)
        self._client = chromadb.PersistentClient(
            path=str(self.persist_dir), settings=Settings(anonymized_telemetry=False)
        )
        if create:
            self._col = self._client.get_or_create_collection(
                name=self.collection_name,
                embedding_function=None,
                metadata={"hnsw:space": "cosine", "embedder": embedder_name},
            )
        else:
            try:
                self._col = self._client.get_collection(name=self.collection_name, embedding_function=None)
            except Exception as exc:  # noqa: BLE001 - Chroma cambia el tipo de excepcion entre versiones
                raise FileNotFoundError(
                    f"No existe la coleccion '{self.collection_name}' en {self.persist_dir}; ejecute build_index."
                ) from exc

    def count(self) -> int:
        return self._col.count()

    def reset(self) -> None:
        """Elimina y recrea la coleccion de este embedder."""
        meta = self._col.metadata
        self._client.delete_collection(self.collection_name)
        self._col = self._client.get_or_create_collection(
            name=self.collection_name, embedding_function=None, metadata=meta
        )

    def drop(self) -> None:
        """Elimina la coleccion de este embedder (la instancia queda inutilizable)."""
        self._client.delete_collection(self.collection_name)

    def upsert(self, chunks: Sequence[Chunk], embeddings: Sequence[Sequence[float]], batch_size: int = 500) -> int:
        if len(chunks) != len(embeddings):
            raise ValueError("chunks y embeddings deben tener la misma longitud")
        for i in range(0, len(chunks), batch_size):
            lote = chunks[i : i + batch_size]
            self._col.upsert(
                ids=[c.chunk_id for c in lote],
                embeddings=[list(map(float, e)) for e in embeddings[i : i + batch_size]],
                documents=[c.texto for c in lote],
                metadatas=[record_metadata(c) for c in lote],
            )
        return len(chunks)

    def delete_doc(self, doc_id: str) -> None:
        self._col.delete(where={"doc_id": {"$eq": doc_id}})

    def doc_ids(self) -> list[str]:
        res = self._col.get(include=["metadatas"])
        return sorted({str(m["doc_id"]) for m in res["metadatas"] or []})

    def get(self, ids: Sequence[str]) -> dict[str, VectorHit]:
        """Registros por id (score 0.0: no proviene de una consulta)."""
        if not ids:
            return {}
        res = self._col.get(ids=list(ids), include=["documents", "metadatas"])
        return {
            cid: VectorHit(cid, 0.0, doc or "", dict(meta or {}))
            for cid, doc, meta in zip(res["ids"], res["documents"], res["metadatas"])
        }

    def query(self, vector: Sequence[float], k: int, where: dict[str, Any] | None = None) -> list[VectorHit]:
        total = self.count()
        if total == 0 or k <= 0:
            return []
        res = self._col.query(
            query_embeddings=[list(map(float, vector))],
            n_results=min(k, total),
            where=where,
            include=["documents", "metadatas", "distances"],
        )
        ids = res["ids"][0]
        docs = (res.get("documents") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        return [
            VectorHit(cid, 1.0 - float(dist), doc or "", dict(meta or {}))
            for cid, doc, meta, dist in zip(ids, docs, metas, dists)
        ]
