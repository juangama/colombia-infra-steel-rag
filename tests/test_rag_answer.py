"""Tests de src/rag/answer.

TODOS LOS DATOS SON FICTICIOS: doc_id, titulos, montos y proyectos fueron inventados para las
pruebas y no representan cifras oficiales reales. No se usan src/rag/index ni src/rag/corpus.
"""

from __future__ import annotations

import pytest

from src.rag.answer import (
    AnswerService,
    ExtractiveLLM,
    GeminiLLM,
    LLMNoDisponibleError,
    build_context,
    build_system_prompt,
    detect_conflicts,
    extract_amounts,
    extract_figures,
    get_llm,
)
from src.rag.answer.prompts import build_user_prompt
from src.rag.policy import load_policy
from src.rag.schemas import Chunk, DocumentMetadata, RetrievalQuery, RetrievedChunk

POLICY = load_policy()
URL_POR_NIVEL = {
    1: "https://www.dnp.gov.co/ficticio",
    2: "https://infraestructura.org.co/ficticio",
    3: "https://www.portafolio.co/ficticio",
}


def ev(doc_id: str, nivel: int, texto: str, rank: int = 1, score: float = 0.9,
       entidades: list[str] | None = None, estado: str = "aprobado") -> RetrievedChunk:
    """Fragmento FICTICIO para pruebas."""
    meta = DocumentMetadata(
        doc_id=doc_id,
        titulo=f"FICTICIO {doc_id}",
        entidad_emisora="Entidad ficticia",
        nivel_verificacion=nivel,
        tipo_documento="prueba",
        url_oficial=URL_POR_NIVEL[nivel],
        estado_auditoria=estado,
        entidades_mencionadas=entidades or [],
    )
    chunk = Chunk(doc_id=doc_id, posicion=0, texto=texto, seccion="Resumen", metadata=meta)
    return RetrievedChunk(chunk=chunk, score_final=score, rank=rank)


class FakeRetriever:
    def __init__(self, evidencias: list[RetrievedChunk]):
        self.evidencias = evidencias
        self.llamadas = 0

    def retrieve(self, query: RetrievalQuery) -> list[RetrievedChunk]:
        self.llamadas += 1
        return list(self.evidencias)


class FakeLLM:
    name = "fake"

    def __init__(self, respuesta: str):
        self.respuesta = respuesta
        self.prompts: list[tuple[str, str]] = []

    def generate(self, system: str, prompt: str) -> str:
        self.prompts.append((system, prompt))
        return self.respuesta


class BrokenLLM:
    name = "roto"

    def generate(self, system: str, prompt: str) -> str:
        raise ConnectionError("proveedor caido (simulado)")


# Datos ficticios reutilizables.
N1_METRO = ev("FIC-DNP-001", 1, "El costo estimado de la Linea Ficticia del Metro de Villa Prueba es de $4,8 billones.", rank=1)
N3_METRO = ev("FIC-PRENSA-001", 3, "Segun el alcalde, la Linea Ficticia del Metro de Villa Prueba costara $6,5 billones.", rank=2)
N3_VIVIENDA = ev("FIC-PRENSA-002", 3, "El programa ficticio de vivienda rural recibira $1,2 billones en 2027.", rank=2)
Q = RetrievalQuery(pregunta="Cual es el costo de la Linea Ficticia del Metro de Villa Prueba?")


def servicio(evidencias, llm, **kw) -> AnswerService:
    return AnswerService(FakeRetriever(evidencias), llm, policy=POLICY, **kw)


# ---------------------------------------------------------------- cifras


@pytest.mark.parametrize(
    ("texto", "valor", "moneda"),
    [
        ("$4,8 billones", 4.8e12, "COP"),
        ("4.8 billones de pesos", 4.8e12, "COP"),
        ("1.200 millones", 1.2e9, "COP"),
        ("COP 350 mil millones", 3.5e11, "COP"),
        ("$ 650.399.558.495", 650_399_558_495.0, "COP"),
        ("US$ 2.000 millones", 2.0e9, "USD"),
    ],
)
def test_parseo_formatos_de_cifras(texto, valor, moneda):
    cifras = extract_amounts(f"El monto ficticio es {texto} segun el documento.")
    assert len(cifras) == 1
    c = cifras[0]
    assert c.valor == pytest.approx(valor)
    assert c.moneda == moneda
    assert c.texto.startswith(texto.split()[0])
    assert c.tipo == "monto"


def test_porcentajes_anios_y_no_montos():
    figs = extract_figures("En 2026 la ejecucion ficticia crecio 12,5% y beneficiara a 50 millones de habitantes.")
    assert [(f.tipo, f.valor) for f in figs] == [("anio", 2026.0), ("porcentaje", 12.5)]
    texto = "Hay 10 mil viviendas."
    assert extract_amounts(texto) == []


def test_posicion_y_texto_original():
    texto = "Inversion ficticia: $4,8 billones."
    c = extract_amounts(texto)[0]
    assert texto[c.inicio:c.fin] == c.texto == "$4,8 billones"


# ---------------------------------------------------------------- abstencion


def test_abstencion_sin_evidencia():
    llm = FakeLLM("no deberia llamarse [X-1]")
    ans = servicio([], llm).answer(Q)
    assert ans.abstencion is True
    assert ans.respuesta == POLICY.politica_abstencion
    assert "Falta" in ans.motivo_abstencion
    assert llm.prompts == []


def test_abstencion_bajo_umbral_de_score():
    ans = servicio([ev("FIC-DNP-002", 1, "Texto ficticio.", score=0.1)], FakeLLM("x [FIC-DNP-002]"), min_score=0.5).answer(Q)
    assert ans.abstencion is True
    assert "score minimo" in ans.motivo_abstencion


def test_descarta_documentos_no_aprobados():
    borrador = ev("FIC-DNP-003", 1, "Dato ficticio en borrador.", estado="borrador")
    ans = servicio([borrador], FakeLLM("Dato [FIC-DNP-003]")).answer(Q)
    assert ans.abstencion is True
    assert any(a.startswith("evidencia_descartada") for a in ans.alertas)


# ---------------------------------------------------------------- citas


def test_elimina_citas_inventadas():
    llm = FakeLLM("El costo es $4,8 billones [FIC-DNP-001] segun el plan [DOC-INVENTADO].")
    ans = servicio([N1_METRO], llm).answer(Q)
    assert ans.abstencion is False
    assert "[DOC-INVENTADO]" not in ans.respuesta
    assert "[FIC-DNP-001]" in ans.respuesta
    assert any("cita_invalida" in a and "DOC-INVENTADO" in a for a in ans.alertas)
    assert [c.doc_id for c in ans.citas] == ["FIC-DNP-001"]
    cita = ans.citas[0]
    assert cita.nivel_verificacion == 1 and cita.url_oficial.startswith("https://www.dnp.gov.co")
    assert cita.chunk_id == N1_METRO.chunk.chunk_id


def test_abstencion_si_no_queda_ninguna_cita():
    ans = servicio([N1_METRO], FakeLLM("El costo es $4,8 billones [OTRO-DOC].")).answer(Q)
    assert ans.abstencion is True
    assert ans.respuesta == POLICY.politica_abstencion
    assert "cita valida" in ans.motivo_abstencion
    assert any("cita_invalida" in a for a in ans.alertas)


def test_respuesta_sin_citas_es_abstencion():
    ans = servicio([N1_METRO], FakeLLM("El costo es alto.")).answer(Q)
    assert ans.abstencion is True


# ---------------------------------------------------------------- validacion de cifras


def test_cifra_respaldada_por_nivel_1_con_redondeo():
    n1 = ev("FIC-DNP-004", 1, "El valor ficticio del contrato es $ 4.812.345.000.000.")
    ans = servicio([n1], FakeLLM("El contrato vale $4,8 billones [FIC-DNP-004].")).answer(Q)
    assert not any(a.startswith("cifra_") for a in ans.alertas)


def test_cifra_sin_respaldo_oficial():
    ans = servicio([N1_METRO], FakeLLM("El costo sera de $9 billones [FIC-DNP-001].")).answer(Q)
    assert ans.abstencion is False
    assert any(a.startswith("cifra_sin_respaldo_oficial") and "$9 billones" in a for a in ans.alertas)


def test_cifra_solo_prensa():
    ans = servicio([N1_METRO, N3_METRO], FakeLLM("Costara $6,5 billones [FIC-PRENSA-001].")).answer(Q)
    assert any(a.startswith("cifra_solo_prensa") and "FIC-PRENSA-001" in a for a in ans.alertas)
    assert not any(a.startswith("cifra_sin_respaldo_oficial") for a in ans.alertas)


# ---------------------------------------------------------------- conflictos


def test_conflicto_n1_vs_n3_detectado():
    alertas = detect_conflicts([N1_METRO, N3_METRO])
    assert len(alertas) == 1
    a = alertas[0]
    assert a.startswith("conflicto_entre_niveles")
    assert "FIC-DNP-001" in a and "FIC-PRENSA-001" in a
    assert "Prevalece la cifra de Nivel 1" in a


def test_conflicto_aparece_en_answer():
    ans = servicio([N1_METRO, N3_METRO], FakeLLM("Cuesta $4,8 billones [FIC-DNP-001].")).answer(Q)
    assert any(a.startswith("conflicto_entre_niveles") for a in ans.alertas)


def test_no_conflicto_con_cifras_no_relacionadas():
    assert detect_conflicts([N1_METRO, N3_VIVIENDA]) == []


def test_no_conflicto_si_cifras_coinciden_o_mismo_nivel():
    n3_igual = ev("FIC-PRENSA-003", 3, "La Linea Ficticia del Metro de Villa Prueba costara 4.8 billones de pesos.")
    assert detect_conflicts([N1_METRO, n3_igual]) == []
    otro_n1 = ev("FIC-DNP-005", 1, "La Linea Ficticia del Metro de Villa Prueba costara $6,5 billones.")
    assert detect_conflicts([N1_METRO, otro_n1]) == []


def test_conflicto_por_entidades_mencionadas():
    a = ev("FIC-DNP-006", 1, "La concesion ficticia Ruta Prueba tendra un capex de $2,0 billones.", entidades=["ANI"])
    b = ev("FIC-PRENSA-004", 3, "El capex anunciado alcanzara $2,6 billones.", entidades=["ANI"])
    assert len(detect_conflicts([a, b])) == 1
    sin_entidad = ev("FIC-PRENSA-005", 3, "El capex anunciado alcanzara $2,6 billones.")
    assert detect_conflicts([a, sin_entidad]) == []


# ---------------------------------------------------------------- prompts


def test_prompts_contienen_reglas_y_contexto():
    system = build_system_prompt(POLICY)
    assert POLICY.politica_abstencion in system
    assert "[doc_id]" in system or "[DNP" in system
    assert "declaracion/anuncio" in system
    ctx = build_context([N1_METRO, N3_METRO])
    assert ctx.startswith("[1] FIC-DNP-001 | Nivel 1 | FICTICIO FIC-DNP-001 | Resumen\n")
    assert "[2] FIC-PRENSA-001 | Nivel 3 |" in ctx


# ---------------------------------------------------------------- ExtractiveLLM


def test_extractive_determinista_y_solo_usa_evidencia():
    evidencias = [N3_METRO, N1_METRO, N3_VIVIENDA]
    system = build_system_prompt(POLICY)
    prompt = build_user_prompt(Q.pregunta, evidencias)
    llm = ExtractiveLLM()
    r1 = llm.generate(system, prompt)
    assert r1 == llm.generate(system, prompt) == ExtractiveLLM().generate(system, prompt)
    lineas = [l for l in r1.splitlines() if l.startswith("- ")]
    assert lineas
    # Nivel 1 primero.
    assert lineas[0].endswith("[FIC-DNP-001]")
    textos = [e.chunk.texto for e in evidencias]
    for l in lineas:
        oracion = l[2:].rsplit(" [", 1)[0].replace("Declaracion/anuncio de prensa (no es dato oficial): ", "")
        assert any(oracion in t for t in textos)
    assert "Declaracion/anuncio" in r1  # la cifra de prensa se rotula


def test_extractive_se_abstiene_sin_solapamiento():
    prompt = build_user_prompt("Pregunta sobre astronomia lunar", [N1_METRO])
    r = ExtractiveLLM().generate(build_system_prompt(POLICY), prompt)
    assert POLICY.politica_abstencion in r
    assert "[" not in r


def test_servicio_con_extractive_end_to_end():
    ans = servicio([N1_METRO, N3_METRO], ExtractiveLLM()).answer(Q)
    assert ans.abstencion is False
    assert {c.doc_id for c in ans.citas} >= {"FIC-DNP-001"}
    assert any(a.startswith("conflicto_entre_niveles") for a in ans.alertas)


# ---------------------------------------------------------------- fallback y fabrica


def test_fallback_si_el_llm_falla():
    ans = servicio([N1_METRO], BrokenLLM()).answer(Q)
    assert ans.abstencion is False
    assert any(a.startswith("llm_fallback") and "roto" in a for a in ans.alertas)
    assert "[FIC-DNP-001]" in ans.respuesta


def test_gemini_sin_key_falla_con_mensaje_claro(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(LLMNoDisponibleError, match="GEMINI_API_KEY"):
        GeminiLLM()


def test_gemini_con_key_pero_sin_sdk(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def sin_sdk(name, *args, **kwargs):
        if name.startswith(("google", "langchain_google_genai")):
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setenv("GEMINI_API_KEY", "clave-ficticia")
    monkeypatch.setattr(builtins, "__import__", sin_sdk)
    with pytest.raises(LLMNoDisponibleError, match="google-genai"):
        GeminiLLM()


def test_get_llm(monkeypatch):
    monkeypatch.delenv("RAG_LLM", raising=False)
    assert isinstance(get_llm(), ExtractiveLLM)
    monkeypatch.setenv("RAG_LLM", "extractive")
    assert isinstance(get_llm(), ExtractiveLLM)
    with pytest.raises(ValueError):
        get_llm("desconocido")


def test_dividir_oraciones_une_saltos_blandos_de_markdown():
    from src.rag.answer.llm import dividir_oraciones

    texto = "El programa ficticio tiene un aval fiscal\nde $4,8 billones para 2027. Otra frase.\n\n| a | b |\n| 1 | 2 |"
    oraciones = dividir_oraciones(texto)
    assert oraciones[0] == "El programa ficticio tiene un aval fiscal de $4,8 billones para 2027."
    assert "| a | b |" in oraciones and "| 1 | 2 |" in oraciones
