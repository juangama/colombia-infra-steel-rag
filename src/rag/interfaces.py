"""Interfaces (Protocol) COMPARTIDAS del Flujo A. Permiten cambiar proveedor de embeddings/LLM
sin tocar el resto, y probar todo offline con implementaciones deterministas.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from src.rag.schemas import RetrievalQuery, RetrievedChunk


@runtime_checkable
class Embedder(Protocol):
    name: str
    dim: int

    def embed_documents(self, textos: list[str]) -> list[list[float]]: ...

    def embed_query(self, texto: str) -> list[float]: ...


@runtime_checkable
class Retriever(Protocol):
    def retrieve(self, query: RetrievalQuery) -> list[RetrievedChunk]: ...


@runtime_checkable
class LLM(Protocol):
    name: str

    def generate(self, system: str, prompt: str) -> str: ...
