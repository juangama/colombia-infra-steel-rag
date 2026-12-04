"""Indice del Flujo A: embeddings, indice vectorial (Chroma), indice lexico (BM25) y
recuperacion hibrida con fusion RRF.

Uso tipico:
    from src.rag.index import build_index, HybridRetriever, get_embedder
    emb = get_embedder()                 # RAG_EMBEDDER=hashing|gemini
    build_index(chunks, emb)             # persiste en CHROMA_DB_PATH
    HybridRetriever(embedder=emb).retrieve(RetrievalQuery(pregunta="..."))
"""

from src.rag.index.embedders import (
    EmbedderConfigError,
    GeminiEmbedder,
    HashingEmbedder,
    get_embedder,
)
from src.rag.index.filters import build_where, matches_policy, matches_tag
from src.rag.index.hybrid import DEFAULT_NIVEL_PRIOR, HybridRetriever, reciprocal_rank_fusion
from src.rag.index.indexer import (
    IndexMismatchError,
    IndexNotFoundError,
    IndexStats,
    build_index,
    check_manifest,
    default_persist_dir,
    load_manifest,
)
from src.rag.index.lexical import BM25Index, tokenize
from src.rag.index.vector_store import ChromaVectorStore, VectorHit

__all__ = [
    "BM25Index",
    "ChromaVectorStore",
    "DEFAULT_NIVEL_PRIOR",
    "EmbedderConfigError",
    "GeminiEmbedder",
    "HashingEmbedder",
    "HybridRetriever",
    "IndexMismatchError",
    "IndexNotFoundError",
    "IndexStats",
    "VectorHit",
    "build_index",
    "build_where",
    "check_manifest",
    "default_persist_dir",
    "get_embedder",
    "load_manifest",
    "matches_policy",
    "matches_tag",
    "reciprocal_rank_fusion",
    "tokenize",
]
