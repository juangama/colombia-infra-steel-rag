"""Prueba de punta a punta del Flujo A con un corpus FICTICIO: revisar -> aprobar -> indexar -> preguntar."""

from pathlib import Path

import pytest

from src.rag import cli

DOC_N1 = """---
doc_id: "FICTICIO-CONPES-9999"
titulo: "FICTICIO Documento CONPES de prueba para vias"
entidad_emisora: "DNP"
nivel_verificacion: 1
tipo_documento: "conpes"
entidades_mencionadas: ["INVIAS"]
regiones: ["Narino"]
fecha_publicacion: "2026-03-01"
fecha_ingesta: "2026-12-04"
url_oficial: "https://colaboracion.dnp.gov.co/ficticio.pdf"
estado_auditoria: "en_revision"
---

# Resumen

Documento ficticio para pruebas. El programa ficticio Corredor Sur de Prueba tiene un aval fiscal
de $4,8 billones para el periodo 2027-2031, ejecutado por INVIAS en Narino. El programa incluye
puentes y viaductos con alta demanda de acero de refuerzo. Este texto existe solo para probar el
flujo de indexacion y respuesta del sistema y no corresponde a ningun documento real del DNP.
"""

DOC_N3 = """---
doc_id: "FICTICIO-PRENSA-0001"
titulo: "FICTICIO Nota de prensa de prueba"
entidad_emisora: "Portafolio"
nivel_verificacion: 3
tipo_documento: "prensa_cci"
entidades_mencionadas: ["INVIAS"]
regiones: ["Narino"]
fecha_publicacion: "2026-11-28"
fecha_ingesta: "2026-12-04"
url_oficial: "https://www.portafolio.co/ficticio"
estado_auditoria: "aprobado"
---

# Anuncio

Nota ficticia para pruebas. Un vocero afirmo que el programa ficticio Corredor Sur de Prueba
tendra $9,5 billones de inversion para el periodo 2027-2031, ejecutado por INVIAS en Narino. Este
texto existe solo para probar la politica de niveles y no corresponde a ninguna nota real publicada.
"""

DOC_MAL_NIVEL = DOC_N3.replace("FICTICIO-PRENSA-0001", "FICTICIO-PRENSA-0002").replace(
    "nivel_verificacion: 3", "nivel_verificacion: 1"
)


@pytest.fixture()
def corpus(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "corpus"
    (root / "conpes").mkdir(parents=True)
    (root / "prensa").mkdir()
    (root / "conpes" / "FICTICIO-CONPES-9999.md").write_text(DOC_N1, encoding="utf-8")
    (root / "prensa" / "FICTICIO-PRENSA-0001.md").write_text(DOC_N3, encoding="utf-8")
    (root / "prensa" / "FICTICIO-PRENSA-0002.md").write_text(DOC_MAL_NIVEL, encoding="utf-8")
    monkeypatch.setenv("CHROMA_DB_PATH", str(tmp_path / "chroma"))
    monkeypatch.setenv("DUCKDB_PATH", str(tmp_path / "db.duckdb"))
    monkeypatch.setenv("RAG_EMBEDDER", "hashing")
    monkeypatch.setenv("RAG_LLM", "extractive")
    return root


def test_flujo_completo(corpus, capsys):
    # 1. Revisar: el N1 esta en revision, el falso N1 (dominio de prensa) se rechaza.
    assert cli.main(["--corpus", str(corpus), "revisar"]) == 0
    out = capsys.readouterr().out
    assert "[en_revision] N1 FICTICIO-CONPES-9999" in out
    assert "[RECHAZADO]  FICTICIO-PRENSA-0002" in out and "nivel_inconsistente" in out

    # 2. No se puede aprobar un documento con problemas de gobernanza.
    with pytest.raises(ValueError, match="nivel_inconsistente"):
        cli.aprobar(corpus, "FICTICIO-PRENSA-0002", "tester")

    # 3. Aprobacion humana explicita del N1.
    path = cli.aprobar(corpus, "FICTICIO-CONPES-9999", "tester")
    texto = path.read_text(encoding="utf-8")
    assert 'estado_auditoria: "aprobado"' in texto and "Aprobado para indexacion por tester" in texto

    # 4. Indexar y preguntar.
    assert cli.main(["--corpus", str(corpus), "indexar"]) == 0
    capsys.readouterr()
    assert cli.main(["--corpus", str(corpus), "preguntar", "Cual es el aval fiscal del Corredor Sur de Prueba?", "--json"]) == 0
    import json

    ans = json.loads(capsys.readouterr().out)
    citados = {c["doc_id"] for c in ans["citas"]}
    assert not ans["abstencion"]
    assert "FICTICIO-CONPES-9999" in citados
    assert "FICTICIO-PRENSA-0002" not in citados  # rechazado nunca se indexa
    assert any("conflicto" in a for a in ans["alertas"])  # 4,8 (N1) vs 9,5 (N3)

    # 5. Solo fuentes oficiales.
    assert cli.main(["--corpus", str(corpus), "preguntar", "aval fiscal Corredor Sur de Prueba", "--nivel-max", "1", "--json"]) == 0
    ans = json.loads(capsys.readouterr().out)
    assert {c["doc_id"] for c in ans["citas"]} == {"FICTICIO-CONPES-9999"}


def test_indexar_sin_aprobados_avisa(corpus):
    (corpus / "prensa" / "FICTICIO-PRENSA-0001.md").unlink()
    assert cli.main(["--corpus", str(corpus), "indexar"]) == 1


def test_aprobar_doc_inexistente(corpus):
    with pytest.raises(ValueError, match="No existe"):
        cli.aprobar(corpus, "NO-EXISTE", "tester")
