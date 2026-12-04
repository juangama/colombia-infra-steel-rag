"""Embedders del Flujo A.

- `HashingEmbedder`: determinista y offline (hashing de palabras + n-gramas de caracteres).
  Sirve para tests y para operar sin API key; no captura sinonimia, solo solapamiento lexico
  difuso (tolera tildes, plurales y errores de tipeo leves).
- `GeminiEmbedder`: embeddings de Google Gemini. El SDK se importa de forma perezosa, de modo que
  el paquete se puede importar aunque el SDK no este instalado; falla solo al instanciar.
"""

from __future__ import annotations

import hashlib
import importlib
import math
import os
import re
import time
from typing import Any, Callable

from src.extraction.text_utils import normalize_text


class EmbedderConfigError(RuntimeError):
    """Configuracion invalida o dependencia ausente para un embedder."""


_WORD_RE = re.compile(r"[a-z0-9]+")


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        return vec
    return [v / norm for v in vec]


class HashingEmbedder:
    """Embedding por 'feature hashing' de palabras normalizadas y n-gramas de caracteres.

    Usa blake2b (no `hash()`, que cambia entre procesos) para ser determinista.
    Cada caracteristica suma +/-peso en un bucket; el vector final se normaliza L2.
    """

    def __init__(
        self,
        dim: int = 512,
        ngram_range: tuple[int, int] = (3, 5),
        peso_palabra: float = 1.0,
        peso_ngrama: float = 0.5,
    ) -> None:
        if dim < 8:
            raise ValueError("dim debe ser >= 8")
        self.dim = int(dim)
        self.ngram_range = ngram_range
        self.peso_palabra = peso_palabra
        self.peso_ngrama = peso_ngrama
        self.name = f"hashing-{self.dim}"

    def _bucket(self, feature: str) -> tuple[int, float]:
        h = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(h[:4], "little") % self.dim
        signo = 1.0 if h[4] & 1 else -1.0
        return idx, signo

    def _features(self, texto: str) -> list[tuple[str, float]]:
        feats: list[tuple[str, float]] = []
        palabras = _WORD_RE.findall(normalize_text(texto))
        nmin, nmax = self.ngram_range
        for w in palabras:
            feats.append(("w:" + w, self.peso_palabra))
            padded = f" {w} "
            for n in range(nmin, nmax + 1):
                if len(padded) < n:
                    continue
                for i in range(len(padded) - n + 1):
                    feats.append(("c:" + padded[i : i + n], self.peso_ngrama))
        return feats

    def _embed(self, texto: str) -> list[float]:
        vec = [0.0] * self.dim
        for feat, peso in self._features(texto):
            idx, signo = self._bucket(feat)
            vec[idx] += signo * peso
        return _l2_normalize(vec)

    def embed_documents(self, textos: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in textos]

    def embed_query(self, texto: str) -> list[float]:
        return self._embed(texto)


DEFAULT_GEMINI_MODEL = "gemini-embedding-001"
DEFAULT_GEMINI_DIM = 768


class GeminiEmbedder:
    """Embeddings de Gemini via `google-genai` (preferido) o `langchain_google_genai`.

    Configuracion por entorno:
      GEMINI_API_KEY            (obligatoria)
      GEMINI_EMBEDDING_MODEL    (por defecto 'gemini-embedding-001')
      GEMINI_EMBEDDING_DIM      (por defecto 768; se pide como output_dimensionality)
    Los vectores se normalizan L2 (con dimensionalidad reducida Gemini no los normaliza).
    """

    def __init__(
        self,
        model: str | None = None,
        dim: int | None = None,
        api_key: str | None = None,
        batch_size: int = 100,
        max_retries: int = 4,
        backoff_s: float = 2.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.model = model or os.getenv("GEMINI_EMBEDDING_MODEL") or DEFAULT_GEMINI_MODEL
        self.dim = int(dim or os.getenv("GEMINI_EMBEDDING_DIM") or DEFAULT_GEMINI_DIM)
        self.name = f"gemini-{self.model.removeprefix('models/')}-{self.dim}"
        self.batch_size = max(1, int(batch_size))
        self.max_retries = max(0, int(max_retries))
        self.backoff_s = backoff_s
        self._sleep = sleep

        self._backend, self._sdk = self._load_sdk()
        key = api_key or os.getenv("GEMINI_API_KEY", "")
        if not key or key.strip() in {"", "your_gemini_api_key_here"}:
            raise EmbedderConfigError(
                "GeminiEmbedder requiere la variable de entorno GEMINI_API_KEY (ver .env.example). "
                "Para operar sin API key use RAG_EMBEDDER=hashing."
            )
        self._client = self._make_client(key)

    # -- carga perezosa del SDK -------------------------------------------------------------
    @staticmethod
    def _load_sdk() -> tuple[str, Any]:
        try:
            return "google-genai", importlib.import_module("google.genai")
        except ImportError:
            pass
        try:
            return "langchain", importlib.import_module("langchain_google_genai")
        except ImportError:
            pass
        raise EmbedderConfigError(
            "GeminiEmbedder requiere el SDK de Google: instale 'google-genai' "
            "(pip install google-genai) o 'langchain-google-genai'. "
            "Para operar sin SDK ni API key use RAG_EMBEDDER=hashing."
        )

    def _make_client(self, key: str) -> Any:
        if self._backend == "google-genai":
            return self._sdk.Client(api_key=key)
        return self._sdk.GoogleGenerativeAIEmbeddings(model=self._lc_model_name(), google_api_key=key)

    def _lc_model_name(self) -> str:
        return self.model if self.model.startswith("models/") else f"models/{self.model}"

    # -- llamadas ---------------------------------------------------------------------------
    def _call_batch(self, textos: list[str], task_type: str) -> list[list[float]]:
        if self._backend == "google-genai":
            types = importlib.import_module("google.genai.types")
            cfg = types.EmbedContentConfig(task_type=task_type, output_dimensionality=self.dim)
            resp = self._client.models.embed_content(model=self.model, contents=textos, config=cfg)
            return [list(e.values) for e in resp.embeddings]
        # langchain_google_genai
        try:
            return self._client.embed_documents(
                textos, task_type=task_type, output_dimensionality=self.dim
            )
        except TypeError:  # versiones sin output_dimensionality
            return self._client.embed_documents(textos, task_type=task_type)

    def _with_retries(self, textos: list[str], task_type: str) -> list[list[float]]:
        ultimo: Exception | None = None
        for intento in range(self.max_retries + 1):
            try:
                vecs = self._call_batch(textos, task_type)
                break
            except Exception as exc:  # noqa: BLE001 - errores de red/cuota del SDK
                ultimo = exc
                if intento >= self.max_retries:
                    raise RuntimeError(
                        f"Gemini embeddings fallo tras {self.max_retries + 1} intentos: {exc}"
                    ) from exc
                self._sleep(self.backoff_s * (2**intento))
        else:  # pragma: no cover
            raise RuntimeError(str(ultimo))
        if len(vecs) != len(textos):
            raise RuntimeError(f"Gemini devolvio {len(vecs)} vectores para {len(textos)} textos")
        out = []
        for v in vecs:
            if len(v) != self.dim:
                raise RuntimeError(
                    f"Dimension inesperada {len(v)} (esperada {self.dim}); ajuste GEMINI_EMBEDDING_DIM."
                )
            out.append(_l2_normalize([float(x) for x in v]))
        return out

    def embed_documents(self, textos: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(textos), self.batch_size):
            out.extend(self._with_retries(textos[i : i + self.batch_size], "RETRIEVAL_DOCUMENT"))
        return out

    def embed_query(self, texto: str) -> list[float]:
        return self._with_retries([texto], "RETRIEVAL_QUERY")[0]


def get_embedder(name: str | None = None) -> HashingEmbedder | GeminiEmbedder:
    """Fabrica de embedders. `name` o env RAG_EMBEDDER: 'hashing' (defecto) o 'gemini'."""
    elegido = (name or os.getenv("RAG_EMBEDDER") or "hashing").strip().lower()
    if elegido in {"hashing", "hash", "offline"}:
        return HashingEmbedder(dim=int(os.getenv("RAG_HASHING_DIM", "512")))
    if elegido in {"gemini", "google"}:
        return GeminiEmbedder()
    raise ValueError(f"Embedder desconocido: {elegido!r}. Opciones: 'hashing', 'gemini'.")
