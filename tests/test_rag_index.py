"""Tests del modulo src/rag/index (embeddings, Chroma, BM25, recuperacion hibrida).

Todos los documentos son FICTICIOS (doc_id con prefijo 'FICTICIO-'): solo prueban la mecanica
del indice y no representan cifras ni documentos reales.
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from src.rag.index import (
    BM25Index,
    EmbedderConfigError,
    GeminiEmbedder,
    HashingEmbedder,
    HybridRetriever,
    IndexMismatchError,
    IndexNotFoundError,
    build_index,
    build_where,
    get_embedder,
    reciprocal_rank_fusion,
    tokenize,
)
from src.rag.interfaces import Embedder, Retriever
from src.rag.schemas import Chunk, DocumentMetadata, NivelVerificacion, RetrievalQuery

FICTICIO = "FICTICIO - documento sintetico solo para pruebas"


def _meta(doc_id: str, nivel: int, estado: str = "aprobado", entidades=(), regiones=(), url="https://www.dnp.gov.co/ficticio") -> DocumentMetadata:
    return DocumentMetadata(
        doc_id=doc_id,
        titulo=f"Documento ficticio {doc_id}",
        entidad_emisora="Entidad ficticia",
        nivel_verificacion=NivelVerificacion(nivel),
        tipo_documento="ficticio",
        url_oficial=url,
        estado_auditoria=estado,
        entidades_mencionadas=list(entidades),
        regiones=list(regiones),
        observaciones=FICTICIO,
    )


def _chunks(meta: DocumentMetadata, textos: list[str]) -> list[Chunk]:
    return [Chunk(doc_id=meta.doc_id, posicion=i, texto=t, seccion="Resumen", metadata=meta) for i, t in enumerate(textos)]


@pytest.fixture
def corpus() -> list[Chunk]:
    m_conpes = _meta("FICTICIO-CONPES-4120", 1, entidades=["ANI", "INVIAS"], regiones=["Antioquia", "Bogotá"])
    m_pnd = _meta("FICTICIO-PND-2026", 1, entidades=["DNP"], regiones=["Nacional"])
    m_gremio = _meta("FICTICIO-GREMIO-ACERO", 2, entidades=["Camacero"], regiones=["Bogotá"], url="https://www.camacero.org/ficticio")
    m_prensa = _meta("FICTICIO-PRENSA-METRO", 3, entidades=["Empresa Metro"], regiones=["Bogotá"], url="https://www.eltiempo.com/ficticio")
    m_borrador = _meta("FICTICIO-BORRADOR", 1, estado="borrador", entidades=["ANI"], regiones=["Antioquia"])
    return (
        _chunks(m_conpes, [
            "El documento CONPES 4120 declara la importancia estrategica de las autopistas 4G y sus puentes.",
            "Las concesiones viales de cuarta generacion requieren acero de refuerzo en viaductos.",
        ])
        + _chunks(m_pnd, [
            "El Plan Nacional de Desarrollo proyecta inversion en infraestructura de transporte hasta 2026.",
            "Las regiones priorizan vias terciarias y conectividad regional.",
        ])
        + _chunks(m_gremio, [
            "El consumo aparente de acero en construccion crecio segun el gremio siderurgico.",
            "Los puentes metalicos demandan acero estructural y perfiles laminados.",
        ])
        + _chunks(m_prensa, [
            "La prensa anuncia el avance de obra del metro elevado con vigas de acero.",
        ])
        + _chunks(m_borrador, [
            "Borrador: CONPES 4120 acero autopistas 4G puentes viaductos acero acero.",
        ])
    )


@pytest.fixture
def index_dir(tmp_path: Path, corpus: list[Chunk]) -> Path:
    d = tmp_path / "chroma"
    build_index(corpus, HashingEmbedder(), d)
    return d


def _retriever(d: Path) -> HybridRetriever:
    return HybridRetriever(d, HashingEmbedder())


# --- embedders -------------------------------------------------------------------------------

def test_hashing_embedder_determinista_y_normalizado():
    a, b = HashingEmbedder(dim=128), HashingEmbedder(dim=128)
    v1 = a.embed_query("Inversión en puentes de acero")
    assert v1 == b.embed_query("Inversión en puentes de acero")
    assert v1 == a.embed_documents(["Inversión en puentes de acero"])[0]
    assert len(v1) == 128 and abs(sum(x * x for x in v1) - 1.0) < 1e-9
    # Las tildes no cambian el vector.
    assert a.embed_query("inversion en puentes de acero") == v1
    assert isinstance(a, Embedder) and a.name == "hashing-128"


def test_hashing_embedder_similitud_lexica():
    e = HashingEmbedder()
    q = e.embed_query("puentes de acero")
    cerca = e.embed_query("acero para puentes metalicos")
    lejos = e.embed_query("educacion rural y salud publica")
    dot = lambda x, y: sum(i * j for i, j in zip(x, y))  # noqa: E731
    assert dot(q, cerca) > dot(q, lejos)


def test_get_embedder_por_defecto_y_desconocido(monkeypatch):
    monkeypatch.delenv("RAG_EMBEDDER", raising=False)
    assert isinstance(get_embedder(), HashingEmbedder)
    with pytest.raises(ValueError, match="desconocido"):
        get_embedder("no-existe")


def test_gemini_sin_sdk_falla_claro(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setitem(sys.modules, "google.genai", None)
    monkeypatch.setitem(sys.modules, "langchain_google_genai", None)
    with pytest.raises(EmbedderConfigError, match="google-genai"):
        GeminiEmbedder()
    monkeypatch.setenv("RAG_EMBEDDER", "gemini")
    with pytest.raises(EmbedderConfigError, match="RAG_EMBEDDER=hashing"):
        get_embedder()


def _fake_genai(fallos: int = 0, dim: int = 8):
    """Modulo google.genai falso (sin red) que falla `fallos` veces antes de responder."""
    estado = {"llamadas": 0, "lotes": []}

    class _Models:
        def embed_content(self, model, contents, config):
            estado["llamadas"] += 1
            if estado["llamadas"] <= fallos:
                raise ConnectionError("fallo transitorio simulado")
            estado["lotes"].append(len(contents))
            return types.SimpleNamespace(
                embeddings=[types.SimpleNamespace(values=[float(len(t))] * config.output_dimensionality) for t in contents]
            )

    class _Client:
        def __init__(self, api_key):
            self.models = _Models()

    genai = types.ModuleType("google.genai")
    genai.Client = _Client
    gtypes = types.ModuleType("google.genai.types")
    gtypes.EmbedContentConfig = lambda **kw: types.SimpleNamespace(**kw)
    return genai, gtypes, estado


def test_gemini_sin_api_key_falla_claro(monkeypatch):
    genai, gtypes, _ = _fake_genai()
    monkeypatch.setitem(sys.modules, "google.genai", genai)
    monkeypatch.setitem(sys.modules, "google.genai.types", gtypes)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(EmbedderConfigError, match="GEMINI_API_KEY"):
        GeminiEmbedder()


def test_gemini_lotes_y_reintentos_con_sdk_falso(monkeypatch):
    genai, gtypes, estado = _fake_genai(fallos=1, dim=8)
    monkeypatch.setitem(sys.modules, "google.genai", genai)
    monkeypatch.setitem(sys.modules, "google.genai.types", gtypes)
    monkeypatch.setenv("GEMINI_API_KEY", "clave-ficticia")
    monkeypatch.setenv("GEMINI_EMBEDDING_MODEL", "modelo-ficticio")
    esperas: list[float] = []
    emb = GeminiEmbedder(dim=8, batch_size=2, sleep=esperas.append)
    vecs = emb.embed_documents(["a", "bb", "ccc"])
    assert len(vecs) == 3 and all(len(v) == 8 for v in vecs)
    assert estado["lotes"] == [2, 1] and len(esperas) == 1
    assert emb.name == "gemini-modelo-ficticio-8" and isinstance(emb, Embedder)


# --- BM25 ------------------------------------------------------------------------------------

def test_tokenize_tildes_stopwords_plurales_y_codigos():
    toks = tokenize("Las Regiones y los proyectos 4G del CONPES 4120 en 2026")
    assert "region" in toks and "proyecto" in toks
    assert "las" not in toks and "del" not in toks
    assert {"4g", "conpes", "4120", "conpes4120", "2026"} <= set(toks)
    assert tokenize("Inversión") == tokenize("inversion")


def test_bm25_codigo_exacto_y_filtro(corpus):
    idx = BM25Index()
    idx.add(corpus)
    res = idx.search("CONPES 4120", k=5)
    assert res and res[0][0].startswith("FICTICIO-")
    ids = [cid for cid, _ in res]
    assert any(cid.startswith("FICTICIO-CONPES-4120::0000") for cid in ids)
    solo_aprobados = idx.search("CONPES 4120", k=5, filtro=lambda m: m["estado_auditoria"] == "aprobado")
    assert solo_aprobados[0][0].startswith("FICTICIO-CONPES-4120::0000")
    assert all(not c.startswith("FICTICIO-BORRADOR") for c, _ in solo_aprobados)


def test_bm25_remove_y_persistencia(tmp_path, corpus):
    idx = BM25Index()
    idx.add(corpus)
    assert idx.remove_doc("FICTICIO-PND-2026") == 2
    assert "FICTICIO-PND-2026" not in idx.doc_ids()
    p = idx.save(tmp_path / "bm25.json")
    otro = BM25Index.load(p)
    assert otro.chunk_ids() == idx.chunk_ids()
    assert otro.search("puentes acero", 5) == idx.search("puentes acero", 5)


# --- indice hibrido --------------------------------------------------------------------------

def test_where_de_chroma_usa_and():
    w = build_where(RetrievalQuery(pregunta="acero", nivel_maximo=NivelVerificacion.OFICIAL_PRIMARIO))
    assert w == {"$and": [{"estado_auditoria": {"$eq": "aprobado"}}, {"nivel_verificacion": {"$lte": 1}}]}


def test_nunca_devuelve_no_aprobados(index_dir):
    r = _retriever(index_dir)
    assert isinstance(r, Retriever)
    for pregunta in ["CONPES 4120 acero autopistas 4G", "Borrador acero viaductos", "acero puentes"]:
        res = r.retrieve(RetrievalQuery(pregunta=pregunta, k=20))
        assert res
        assert all(x.chunk.metadata.estado_auditoria == "aprobado" for x in res)
        assert all(x.chunk.doc_id != "FICTICIO-BORRADOR" for x in res)


def test_nivel_maximo_1_excluye_2_y_3(index_dir):
    res = _retriever(index_dir).retrieve(
        RetrievalQuery(pregunta="acero puentes metro", k=20, nivel_maximo=NivelVerificacion.OFICIAL_PRIMARIO)
    )
    assert res and {int(x.chunk.metadata.nivel_verificacion) for x in res} == {1}


def test_codigo_exacto_conpes_primero(index_dir):
    res = _retriever(index_dir).retrieve(RetrievalQuery(pregunta="CONPES 4120", k=3))
    top = res[0]
    assert top.chunk.doc_id == "FICTICIO-CONPES-4120" and top.chunk.posicion == 0
    assert top.score_lexico is not None and top.score_lexico > 0


def test_fusion_rrf_combina_listas(index_dir):
    fused = reciprocal_rank_fusion([["a", "b"], ["b", "c"]], k_rrf=60)
    assert set(fused) == {"a", "b", "c"}
    assert fused["b"] == pytest.approx(1 / 62 + 1 / 61)
    assert fused["b"] > fused["a"] > fused["c"]

    res = _retriever(index_dir).retrieve(RetrievalQuery(pregunta="acero estructural para puentes", k=5))
    assert [x.rank for x in res] == list(range(1, len(res) + 1))
    assert all(res[i].score_final >= res[i + 1].score_final for i in range(len(res) - 1))
    assert any(x.score_vector is not None and x.score_lexico is not None for x in res)
    # Hay candidatos solo vectoriales (sin coincidencia lexica) que igual entran a la fusion.
    todos = _retriever(index_dir).retrieve(RetrievalQuery(pregunta="acero estructural para puentes", k=50))
    assert any(x.score_lexico is None and x.score_vector is not None for x in todos)


def test_prior_por_nivel_desempata(index_dir):
    sin_prior = HybridRetriever(index_dir, HashingEmbedder(), nivel_prior={1: 1.0, 2: 1.0, 3: 1.0})
    con_prior = HybridRetriever(index_dir, HashingEmbedder(), nivel_prior={1: 10.0, 2: 1.0, 3: 1.0})
    q = RetrievalQuery(pregunta="acero puentes metro vigas", k=3)
    assert int(con_prior.retrieve(q)[0].chunk.metadata.nivel_verificacion) == 1
    assert sin_prior.retrieve(q)  # sin prior tambien responde


def test_filtro_entidad_y_region(index_dir):
    r = _retriever(index_dir)
    res = r.retrieve(RetrievalQuery(pregunta="acero puentes vias", k=10, entidad="invias"))
    assert res and {x.chunk.doc_id for x in res} == {"FICTICIO-CONPES-4120"}
    res = r.retrieve(RetrievalQuery(pregunta="acero puentes metro", k=10, region="BOGOTA"))
    assert res and all("Bogotá" in x.chunk.metadata.regiones for x in res)
    assert {x.chunk.doc_id for x in res} >= {"FICTICIO-GREMIO-ACERO", "FICTICIO-PRENSA-METRO"}
    assert r.retrieve(RetrievalQuery(pregunta="acero", k=5, entidad="Entidad Inexistente")) == []


def test_reindexar_no_duplica(tmp_path, corpus):
    d = tmp_path / "idx"
    s1 = build_index(corpus, HashingEmbedder(), d)
    s2 = build_index(corpus, HashingEmbedder(), d)
    assert s1.total_chunks == s2.total_chunks == len(corpus)
    # Cambiar el texto de un documento reemplaza sus chunks (no deja huerfanos).
    m = corpus[0].metadata
    nuevo = [Chunk(doc_id=m.doc_id, posicion=0, texto="Version corregida del CONPES 4120.", metadata=m)]
    s3 = build_index(nuevo, HashingEmbedder(), d)
    assert s3.total_chunks == len(corpus) - 1 and s3.docs_actualizados == [m.doc_id]
    res = _retriever(d).retrieve(RetrievalQuery(pregunta="CONPES 4120", k=50))
    textos = [x.chunk.texto for x in res if x.chunk.doc_id == m.doc_id]
    assert textos == ["Version corregida del CONPES 4120."]
    assert len({x.chunk.chunk_id for x in res}) == len(res)


def test_persistencia_y_recarga(index_dir, corpus):
    manifest = json.loads((index_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["embedder"] == "hashing-512" and manifest["dim"] == 512
    assert manifest["n_chunks"] == len(corpus)
    assert manifest["doc_ids"] == sorted({c.doc_id for c in corpus})
    assert manifest["fecha"]
    bm25 = BM25Index.load(index_dir / "bm25.json")
    assert len(bm25) == len(corpus)
    # Un retriever nuevo (otro proceso conceptual) reconstruye Chunks completos.
    res = _retriever(index_dir).retrieve(RetrievalQuery(pregunta="CONPES 4120", k=1))
    original = next(c for c in corpus if c.doc_id == "FICTICIO-CONPES-4120" and c.posicion == 0)
    assert res[0].chunk == original
    assert res[0].chunk.chunk_id == original.chunk_id


def test_embedder_distinto_falla_claro(index_dir, corpus):
    with pytest.raises(IndexMismatchError, match="reindexar"):
        HybridRetriever(index_dir, HashingEmbedder(dim=256))
    with pytest.raises(IndexMismatchError, match="reindexar"):
        build_index(corpus, HashingEmbedder(dim=256), index_dir)
    stats = build_index(corpus, HashingEmbedder(dim=256), index_dir, rebuild=True)
    assert stats.embedder == "hashing-256" and stats.total_chunks == len(corpus)
    assert HybridRetriever(index_dir, HashingEmbedder(dim=256)).retrieve(RetrievalQuery(pregunta="acero"))


def test_indice_inexistente_falla_claro(tmp_path):
    with pytest.raises(IndexNotFoundError, match="build_index"):
        HybridRetriever(tmp_path / "vacio", HashingEmbedder())
