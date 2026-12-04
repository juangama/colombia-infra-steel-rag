"""Recuperacion hibrida: vector (Chroma) + lexica (BM25) fusionadas con Reciprocal Rank Fusion.

score_final = RRF(chunk) * prior[nivel_verificacion]
  RRF(chunk) = sum_listas 1 / (k_rrf + rank_en_lista)
El prior es un multiplicador pequeno que favorece fuentes mas confiables (N1 > N2 > N3) sin
anular la relevancia; los empates se resuelven por nivel (menor es mejor) y luego por chunk_id.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, Mapping

from src.rag.index.embedders import get_embedder
from src.rag.index.filters import build_where, make_predicate, matches_entity_region
from src.rag.index.indexer import (
    BM25_FILENAME,
    IndexNotFoundError,
    check_manifest,
    default_persist_dir,
    load_manifest,
)
from src.rag.index.lexical import BM25Index
from src.rag.index.vector_store import ChromaVectorStore, VectorHit, chunk_from_record
from src.rag.interfaces import Embedder
from src.rag.schemas import RetrievalQuery, RetrievedChunk

DEFAULT_K_RRF = 60
DEFAULT_NIVEL_PRIOR: dict[int, float] = {1: 1.05, 2: 1.02, 3: 1.0}


def reciprocal_rank_fusion(listas: Iterable[list[str]], k_rrf: int = DEFAULT_K_RRF) -> dict[str, float]:
    """Fusion RRF de varias listas ordenadas de ids (rank 1-based)."""
    scores: dict[str, float] = {}
    for lista in listas:
        for rank, cid in enumerate(lista, start=1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k_rrf + rank)
    return scores


class HybridRetriever:
    """Cumple el protocolo `Retriever` del Flujo A."""

    def __init__(
        self,
        persist_dir: str | Path | None = None,
        embedder: Embedder | None = None,
        k_rrf: int = DEFAULT_K_RRF,
        nivel_prior: Mapping[int, float] | None = None,
        candidatos_factor: int = 3,
    ) -> None:
        self.persist_dir = Path(persist_dir) if persist_dir is not None else default_persist_dir()
        self.embedder = embedder if embedder is not None else get_embedder()
        self.k_rrf = int(k_rrf)
        self.nivel_prior = dict(DEFAULT_NIVEL_PRIOR if nivel_prior is None else nivel_prior)
        self.candidatos_factor = max(1, int(candidatos_factor))

        manifest = load_manifest(self.persist_dir)
        bm25_path = self.persist_dir / BM25_FILENAME
        if manifest is None or not bm25_path.exists():
            raise IndexNotFoundError(
                f"No hay indice RAG en {self.persist_dir} (faltan manifest.json/bm25.json). "
                "Construyalo primero con src.rag.index.build_index(chunks, embedder, persist_dir)."
            )
        check_manifest(manifest, self.embedder)
        self.manifest = manifest
        self.bm25 = BM25Index.load(bm25_path)
        self.store = ChromaVectorStore(self.persist_dir, self.embedder.name, create=False)

    def retrieve(self, query: RetrievalQuery) -> list[RetrievedChunk]:
        n_cand = query.k * self.candidatos_factor
        # Con postfiltro de entidad/region se amplia el pool vectorial para no quedarse corto.
        n_vec = n_cand * (4 if (query.entidad or query.region) else 1)

        # Rama vectorial: filtro de politica en Chroma + postfiltro entidad/region.
        vec_hits = self.store.query(self.embedder.embed_query(query.pregunta), n_vec, build_where(query))
        vec_hits = [h for h in vec_hits if matches_entity_region(query, h.metadata)][:n_cand]
        vec_ids = [h.chunk_id for h in vec_hits]
        vec_score = {h.chunk_id: h.score for h in vec_hits}

        # Rama lexica: mismo filtro de politica (y entidad/region) como predicado.
        lex = self.bm25.search(query.pregunta, n_cand, filtro=make_predicate(query))
        lex_ids = [cid for cid, _ in lex]
        lex_score = dict(lex)

        rrf = reciprocal_rank_fusion([vec_ids, lex_ids], self.k_rrf)
        if not rrf:
            return []

        registros: dict[str, VectorHit] = {h.chunk_id: h for h in vec_hits}
        faltantes = [cid for cid in rrf if cid not in registros]
        registros.update(self.store.get(faltantes))

        candidatos = []
        for cid, s in rrf.items():
            reg = registros.get(cid)
            if reg is None:  # inconsistencia BM25/Chroma: se ignora
                continue
            nivel = int(reg.metadata.get("nivel_verificacion", 3))
            candidatos.append((s * self.nivel_prior.get(nivel, 1.0), nivel, cid, reg))
        candidatos.sort(key=lambda t: (-t[0], t[1], t[2]))

        out: list[RetrievedChunk] = []
        for rank, (final, _nivel, cid, reg) in enumerate(candidatos[: query.k], start=1):
            out.append(
                RetrievedChunk(
                    chunk=chunk_from_record(reg.document, reg.metadata),
                    score_vector=vec_score.get(cid),
                    score_lexico=lex_score.get(cid),
                    score_final=final,
                    rank=rank,
                )
            )
        return out
