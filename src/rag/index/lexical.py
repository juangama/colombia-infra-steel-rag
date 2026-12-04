"""Indice lexico BM25 (Okapi) propio, sin dependencias externas.

Tokenizacion pensada para documentos oficiales colombianos:
- minusculas y sin tildes (`normalize_text`), stopwords en espanol;
- stemming ligero de plurales ('proyectos'->'proyecto', 'ciudades'->'ciudad');
- conserva numeros y codigos ('4G', '2026', '1.500') y agrega un token compuesto
  cuando una palabra va seguida de un numero ('CONPES 4120' -> 'conpes', '4120', 'conpes4120'),
  para que las referencias exactas puntuen alto.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Iterable

from src.extraction.text_utils import normalize_text
from src.rag.schemas import Chunk

BM25_FORMAT_VERSION = 1

# Numeros con separadores internos ('1.500', '4,5') o tokens alfanumericos.
_TOKEN_RE = re.compile(r"[0-9]+(?:[.,][0-9]+)+|[a-z0-9]+")

STOPWORDS_ES: frozenset[str] = frozenset(
    """
    a al algo algunas algunos ante antes como con contra cual cuales cuando de del desde donde
    dos durante e el ella ellas ellos en entre era eran es esa esas ese eso esos esta estas este
    esto estos fue fueron ha han hasta hay la las le les lo los mas me mi mientras muy ni no nos
    o otra otras otro otros para pero por porque que quien quienes se sea segun ser si sin sino
    sobre son su sus tal tambien tanto te tiene tienen todo todos tras tu u un una unas uno unos
    y ya cada cual etc asi aun ademas solo sido siendo esta estan estaba estaban
    """.split()
)


# Palabras terminadas en 's' que no son plurales (o siglas) y no deben recortarse.
_NO_STEM: frozenset[str] = frozenset(
    "conpes invias analisis crisis tesis sintesis dosis pais mes gas bus metropolis".split()
)


def _stem(tok: str) -> str:
    """Stemming ligero de plurales espanoles; no toca tokens con digitos ni excepciones."""
    if len(tok) <= 3 or tok in _NO_STEM or any(ch.isdigit() for ch in tok):
        return tok
    if tok.endswith("ces") and len(tok) > 4:
        return tok[:-3] + "z"  # luces -> luz, capataces -> capataz
    if tok.endswith("iones"):
        return tok[:-2]  # regiones -> region, licitaciones -> licitacion
    if tok.endswith("es") and len(tok) > 4 and tok[-3] in "dlrnjy":
        return tok[:-2]  # ciudades -> ciudad, corredores -> corredor, trenes -> tren
    if tok.endswith("s") and tok[-2] in "aeiou":
        return tok[:-1]  # proyectos -> proyecto, puentes -> puente, vias -> via
    return tok


def tokenize(texto: str) -> list[str]:
    """Tokens normalizados, sin stopwords, con stemming ligero y compuestos palabra+numero."""
    crudos = _TOKEN_RE.findall(normalize_text(texto))
    out: list[str] = []
    prev_alpha: str | None = None
    for tok in crudos:
        es_num = tok[0].isdigit() and all(ch.isdigit() or ch in ".," for ch in tok)
        if es_num and prev_alpha:
            out.append(prev_alpha + tok.replace(".", "").replace(",", ""))
        if tok in STOPWORDS_ES:
            prev_alpha = None
            continue
        out.append(_stem(tok))
        prev_alpha = tok if tok.isalpha() else None
    return out


class BM25Index:
    """BM25 Okapi en memoria con persistencia JSON.

    Guarda por chunk: doc_id, frecuencias de terminos, longitud y metadatos planos
    (`Chunk.store_metadata()`), que se pasan al `filtro` durante la busqueda.
    """

    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self._tf: dict[str, Counter[str]] = {}
        self._len: dict[str, int] = {}
        self._doc_of: dict[str, str] = {}
        self._meta: dict[str, dict[str, Any]] = {}
        self._df: Counter[str] = Counter()
        self._total_len = 0

    # -- propiedades ---------------------------------------------------------------------------
    def __len__(self) -> int:
        return len(self._tf)

    def __contains__(self, chunk_id: object) -> bool:
        return chunk_id in self._tf

    @property
    def avgdl(self) -> float:
        return self._total_len / len(self._tf) if self._tf else 0.0

    def doc_ids(self) -> list[str]:
        return sorted(set(self._doc_of.values()))

    def chunk_ids(self) -> list[str]:
        return sorted(self._tf)

    def metadata(self, chunk_id: str) -> dict[str, Any]:
        return self._meta[chunk_id]

    # -- mutacion ------------------------------------------------------------------------------
    def _add_entry(self, chunk_id: str, doc_id: str, tf: Counter[str], meta: dict[str, Any]) -> None:
        if chunk_id in self._tf:
            self._remove_chunk(chunk_id)
        self._tf[chunk_id] = tf
        n = sum(tf.values())
        self._len[chunk_id] = n
        self._total_len += n
        self._doc_of[chunk_id] = doc_id
        self._meta[chunk_id] = meta
        self._df.update(tf.keys())

    def add(self, chunks: Iterable[Chunk]) -> int:
        """Agrega (o reemplaza) chunks. Devuelve cuantos se agregaron."""
        n = 0
        for ch in chunks:
            self._add_entry(ch.chunk_id, ch.doc_id, Counter(tokenize(ch.texto + " " + ch.seccion)), ch.store_metadata())
            n += 1
        return n

    def _remove_chunk(self, chunk_id: str) -> None:
        tf = self._tf.pop(chunk_id)
        self._total_len -= self._len.pop(chunk_id)
        self._doc_of.pop(chunk_id, None)
        self._meta.pop(chunk_id, None)
        for term in tf:
            self._df[term] -= 1
            if self._df[term] <= 0:
                del self._df[term]

    def remove_doc(self, doc_id: str) -> int:
        """Elimina todos los chunks de `doc_id`. Devuelve cuantos se eliminaron."""
        ids = [cid for cid, d in self._doc_of.items() if d == doc_id]
        for cid in ids:
            self._remove_chunk(cid)
        return len(ids)

    # -- busqueda ------------------------------------------------------------------------------
    def _idf(self, term: str) -> float:
        n = len(self._tf)
        df = self._df.get(term, 0)
        return math.log(1.0 + (n - df + 0.5) / (df + 0.5))

    def search(
        self,
        query: str,
        k: int = 10,
        filtro: Callable[[dict[str, Any]], bool] | None = None,
    ) -> list[tuple[str, float]]:
        """Top-k (chunk_id, score) con score > 0. `filtro` recibe los metadatos planos del chunk."""
        terms = [t for t in dict.fromkeys(tokenize(query)) if t in self._df]
        if not terms or not self._tf or k <= 0:
            return []
        avgdl = self.avgdl or 1.0
        idf = {t: self._idf(t) for t in terms}
        scores: dict[str, float] = {}
        for cid, tf in self._tf.items():
            s = 0.0
            dl = self._len[cid]
            for t in terms:
                f = tf.get(t, 0)
                if f:
                    s += idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / avgdl))
            if s > 0 and (filtro is None or filtro(self._meta[cid])):
                scores[cid] = s
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        return ranked[:k]

    # -- persistencia --------------------------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "version": BM25_FORMAT_VERSION,
            "k1": self.k1,
            "b": self.b,
            "chunks": {
                cid: {"doc_id": self._doc_of[cid], "tf": dict(self._tf[cid]), "meta": self._meta[cid]}
                for cid in sorted(self._tf)
            },
        }

    def save(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
        return p

    @classmethod
    def load(cls, path: str | Path) -> "BM25Index":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data.get("version") != BM25_FORMAT_VERSION:
            raise ValueError(f"Version de indice BM25 no soportada: {data.get('version')}; reindexe.")
        idx = cls(k1=float(data["k1"]), b=float(data["b"]))
        for cid, e in data["chunks"].items():
            idx._add_entry(cid, e["doc_id"], Counter(e["tf"]), e["meta"])
        return idx
