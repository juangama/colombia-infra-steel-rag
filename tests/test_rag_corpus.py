"""Tests del corpus del Flujo A (carga, gobernanza, chunking, catalogo).

TODAS las fixtures son FICTICIAS: documentos sinteticos creados en tmp_path con cifras,
titulos y proyectos inventados. No representan documentos oficiales reales.
"""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path

import duckdb
import pytest

from src.rag.corpus import (
    CorpusError,
    build_chunks,
    chunk_document,
    load_catalog_csv,
    load_corpus,
    load_document,
    sync_catalog,
    validate_document,
)
from src.rag.corpus.catalog import CATALOGO_CSV
from src.rag.corpus.governance import MOTIVO_SIN_TEXTO
from src.rag.policy import load_policy

POLICY = load_policy()

PROSA_FICTICIA = (
    "Este es un documento FICTICIO de prueba. La entidad inventada anuncia un programa de "
    "obras viales sinteticas con montos que no corresponden a ninguna fuente real. "
) * 3


def front_matter(**over: object) -> str:
    base = {
        "doc_id": "FICT-N1-001",
        "titulo": "Documento ficticio de prueba",
        "entidad_emisora": "Entidad Ficticia",
        "nivel_verificacion": 1,
        "tipo_documento": "conpes",
        "entidades_mencionadas": '["ANI", "INVIAS"]',
        "regiones": '["Andina"]',
        "fecha_publicacion": '"2026-11-28"',
        "fecha_ingesta": '"2026-12-02"',
        "url_oficial": '"https://www.dnp.gov.co/ficticio"',
        "estado_auditoria": '"aprobado"',
    }
    base.update(over)
    lineas = [f"{k}: {v}" for k, v in base.items() if v is not None]
    return "---\n" + "\n".join(lineas) + "\n---\n"


def write_md(dir_: Path, nombre: str, cuerpo: str = "", **over: object) -> Path:
    path = dir_ / nombre
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(front_matter(**over) + (cuerpo or f"# Resumen\n\n{PROSA_FICTICIA}\n"), encoding="utf-8")
    return path


def make_pdf(path: Path, paginas: list[str]) -> None:
    """Genera un PDF minimo con una linea de texto por pagina usando pypdf."""
    pypdf = pytest.importorskip("pypdf")
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = pypdf.PdfWriter()
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    for texto in paginas:
        page = writer.add_blank_page(width=612, height=792)
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 10 Tf 20 700 Td ({texto}) Tj ET".encode("latin-1"))
        page[NameObject("/Contents")] = writer._add_object(stream)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})
        })
    with path.open("wb") as f:
        writer.write(f)


META_YAML = """doc_id: {doc_id}
titulo: "Informe ficticio en PDF"
entidad_emisora: "Gremio Ficticio"
nivel_verificacion: 2
tipo_documento: informe_sectorial
url_oficial: "https://infraestructura.org.co/ficticio.pdf"
estado_auditoria: aprobado
"""


# ------------------------------------------------------------------ loader
def test_front_matter_valido(tmp_path: Path) -> None:
    doc = load_document(write_md(tmp_path, "ok.md"))
    assert doc.metadata.doc_id == "FICT-N1-001"
    assert doc.metadata.entidades_mencionadas == ["ANI", "INVIAS"]
    assert doc.metadata.fecha_publicacion.isoformat() == "2026-11-28"
    assert doc.texto.startswith("# Resumen")
    assert len(doc.sha256) == 64


def test_front_matter_ausente(tmp_path: Path) -> None:
    path = tmp_path / "sin_fm.md"
    path.write_text("# Sin front-matter\n\nTexto ficticio.", encoding="utf-8")
    with pytest.raises(CorpusError, match="front-matter"):
        load_document(path)


def test_front_matter_campo_faltante(tmp_path: Path) -> None:
    with pytest.raises(CorpusError, match="url_oficial"):
        load_document(write_md(tmp_path, "x.md", url_oficial=None))


def test_front_matter_nivel_invalido(tmp_path: Path) -> None:
    with pytest.raises(CorpusError, match="nivel_verificacion"):
        load_document(write_md(tmp_path, "x.md", nivel_verificacion=7))


def test_txt_sin_meta_falla(tmp_path: Path) -> None:
    path = tmp_path / "nota.txt"
    path.write_text(PROSA_FICTICIA, encoding="utf-8")
    with pytest.raises(CorpusError, match="nota.meta.yaml"):
        load_document(path)


def test_txt_con_meta(tmp_path: Path) -> None:
    (tmp_path / "nota.txt").write_text(PROSA_FICTICIA, encoding="utf-8")
    (tmp_path / "nota.meta.yaml").write_text(META_YAML.format(doc_id="FICT-TXT-1"), encoding="utf-8")
    doc = load_document(tmp_path / "nota.txt")
    assert doc.metadata.nivel_verificacion == 2
    assert validate_document(doc, POLICY) == []


def test_pdf_marcadores_de_pagina(tmp_path: Path) -> None:
    pdf = tmp_path / "informe.pdf"
    make_pdf(pdf, ["Pagina uno ficticia con acero " * 6, "Pagina dos ficticia con puentes " * 6])
    (tmp_path / "informe.meta.yaml").write_text(META_YAML.format(doc_id="FICT-PDF-1"), encoding="utf-8")
    doc = load_document(pdf)
    assert "[pagina 1]" in doc.texto and "[pagina 2]" in doc.texto
    chunks = chunk_document(doc)
    assert [c.seccion for c in chunks] == ["pagina 1", "pagina 2"]
    assert "[pagina" not in chunks[0].texto
    assert "acero" in chunks[0].texto and "puentes" in chunks[1].texto


def test_pdf_escaneado_sin_texto_rechazado(tmp_path: Path) -> None:
    pdf = tmp_path / "escaneado.pdf"
    make_pdf(pdf, ["", ""])
    (tmp_path / "escaneado.meta.yaml").write_text(META_YAML.format(doc_id="FICT-PDF-2"), encoding="utf-8")
    doc = load_document(pdf)
    assert MOTIVO_SIN_TEXTO in validate_document(doc, POLICY)


def test_ignora_plantilla_y_ocultos(tmp_path: Path) -> None:
    write_md(tmp_path, "PLANTILLA_DOCUMENTO.md", estado_auditoria='"borrador"')
    write_md(tmp_path, "_borrador.md", doc_id="FICT-X-1")
    write_md(tmp_path, ".oculto.md", doc_id="FICT-X-2")
    write_md(tmp_path, "sub/valido.md", doc_id="FICT-X-3")
    docs, report = load_corpus(tmp_path, POLICY)
    assert [d.metadata.doc_id for d in docs] == ["FICT-X-3"]
    assert not report.rechazados and not report.no_aprobados


# ------------------------------------------------------------------ gobernanza
def test_prensa_declarada_nivel_1_rechazada(tmp_path: Path) -> None:
    write_md(tmp_path, "prensa.md", doc_id="FICT-P-1", url_oficial='"https://www.portafolio.co/nota-ficticia"')
    docs, report = load_corpus(tmp_path, POLICY)
    assert docs == []
    (rechazo,) = report.rechazados
    assert any(m.startswith("nivel_inconsistente:declarado=1,dominio=3") for m in rechazo.motivos)


def test_dominio_no_permitido(tmp_path: Path) -> None:
    write_md(tmp_path, "blog.md", url_oficial='"https://blog-ficticio.example.com/x"')
    _, report = load_corpus(tmp_path, POLICY)
    assert report.rechazados[0].motivos[0].startswith("dominio_no_permitido")


def test_subdominio_permitido(tmp_path: Path) -> None:
    write_md(tmp_path, "sub.md", url_oficial='"https://colaboracion.dnp.gov.co/CDT/ficticio.pdf"')
    docs, _ = load_corpus(tmp_path, POLICY)
    assert len(docs) == 1


def test_no_aprobado_excluido(tmp_path: Path) -> None:
    write_md(tmp_path, "a.md", doc_id="FICT-A")
    write_md(tmp_path, "b.md", doc_id="FICT-B", estado_auditoria='"en_revision"')
    docs, report = load_corpus(tmp_path, POLICY)
    assert [d.metadata.doc_id for d in docs] == ["FICT-A"]
    assert [d.metadata.doc_id for d in report.no_aprobados] == ["FICT-B"]
    assert report.rechazados == []


def test_doc_id_duplicado_rechaza_ambos(tmp_path: Path) -> None:
    write_md(tmp_path, "uno/a.md", doc_id="FICT-DUP")
    write_md(tmp_path, "dos/b.md", doc_id="FICT-DUP")
    docs, report = load_corpus(tmp_path, POLICY)
    assert docs == []
    assert len(report.rechazados) == 2
    assert set(report.duplicados) == {"FICT-DUP"} and len(report.duplicados["FICT-DUP"]) == 2
    assert all(r.motivos[0].startswith("doc_id_duplicado") for r in report.rechazados)


def test_texto_casi_vacio(tmp_path: Path) -> None:
    write_md(tmp_path, "vacio.md", cuerpo="# Titulo\n\nPoco texto.\n")
    _, report = load_corpus(tmp_path, POLICY)
    assert MOTIVO_SIN_TEXTO in report.rechazados[0].motivos


def test_error_de_carga_no_detiene_corpus(tmp_path: Path) -> None:
    write_md(tmp_path, "bueno.md")
    (tmp_path / "malo.md").write_text("sin front matter", encoding="utf-8")
    docs, report = load_corpus(tmp_path, POLICY)
    assert len(docs) == 1
    assert report.rechazados[0].motivos[0].startswith("error_carga")


# ------------------------------------------------------------------ chunking
CUERPO_SECCIONES = f"""# Resumen

{PROSA_FICTICIA}

## Proyectos mencionados

Parrafo ficticio sobre proyectos inventados.

## Notas

Nota ficticia final.

# Anexo

Texto ficticio del anexo.
"""


def test_rutas_de_seccion(tmp_path: Path) -> None:
    doc = load_document(write_md(tmp_path, "s.md", cuerpo=CUERPO_SECCIONES))
    secciones = [c.seccion for c in chunk_document(doc)]
    assert secciones == ["Resumen", "Resumen > Proyectos mencionados", "Resumen > Notas", "Anexo"]


def _tabla_grande(filas: int) -> str:
    cab = "| Proyecto | Entidad | Monto ficticio (COP) |\n| :--- | :--- | ---: |"
    cuerpo = "\n".join(f"| Proyecto ficticio {i:03d} | Entidad X | {i * 1000} |" for i in range(filas))
    return f"{cab}\n{cuerpo}"


def test_tabla_grande_repite_encabezado(tmp_path: Path) -> None:
    cuerpo = f"# Datos\n\n{PROSA_FICTICIA}\n\n{_tabla_grande(60)}\n"
    doc = load_document(write_md(tmp_path, "t.md", cuerpo=cuerpo))
    chunks = chunk_document(doc, max_chars=500, overlap_chars=50)
    tablas = [c for c in chunks if c.texto.lstrip().startswith("| Proyecto |")]
    assert len(tablas) > 2
    filas_vistas: list[str] = []
    for c in tablas:
        lineas = c.texto.splitlines()
        assert lineas[0] == "| Proyecto | Entidad | Monto ficticio (COP) |"
        assert lineas[1] == "| :--- | :--- | ---: |"
        assert all(l.startswith("|") and l.endswith("|") for l in lineas)  # filas enteras
        assert len(c.texto) <= 500
        filas_vistas.extend(lineas[2:])
    assert len(filas_vistas) == 60 and len(set(filas_vistas)) == 60  # sin perdidas ni overlap


def test_tabla_pequena_no_se_parte(tmp_path: Path) -> None:
    cuerpo = f"# Datos\n\nIntro ficticia.\n\n{_tabla_grande(3)}\n"
    doc = load_document(write_md(tmp_path, "t.md", cuerpo=cuerpo + PROSA_FICTICIA))
    chunks = chunk_document(doc)
    assert sum("| Proyecto ficticio" in c.texto for c in chunks) == 1


def test_overlap_solo_en_prosa(tmp_path: Path) -> None:
    parrafos = "\n\n".join(" ".join(f"p{i}w{j}" for j in range(60)) for i in range(6))
    doc = load_document(write_md(tmp_path, "o.md", cuerpo=f"# Prosa\n\n{parrafos}\n\n{_tabla_grande(2)}\n"))
    chunks = chunk_document(doc, max_chars=700, overlap_chars=100)
    prosa = [c for c in chunks if "|" not in c.texto]
    assert len(prosa) > 1
    for prev, sig in pairwise(prosa):
        assert len(sig.texto) <= 700
        inicio = " ".join(sig.texto.split()[:3])
        assert inicio in prev.texto[-100:]  # el inicio repite la cola del anterior
    con_tabla = [c for c in chunks if "|" in c.texto]
    assert con_tabla and all(c.texto.lstrip().startswith("|") or "p5w" in c.texto for c in con_tabla)


def test_parrafo_gigante_se_divide(tmp_path: Path) -> None:
    gigante = "Frase ficticia sobre acero de refuerzo. " * 200
    doc = load_document(write_md(tmp_path, "g.md", cuerpo=f"# G\n\n{gigante}\n"))
    chunks = chunk_document(doc, max_chars=400, overlap_chars=40)
    assert all(len(c.texto) <= 400 for c in chunks)
    assert [c.posicion for c in chunks] == list(range(len(chunks)))


def test_chunk_id_determinista(tmp_path: Path) -> None:
    cuerpo = CUERPO_SECCIONES + "\n" + _tabla_grande(40)
    doc = load_document(write_md(tmp_path, "d.md", cuerpo=cuerpo))
    ids1 = [c.chunk_id for c in chunk_document(doc, max_chars=400, overlap_chars=60)]
    ids2 = [c.chunk_id for c in chunk_document(load_document(Path(doc.ruta_origen)), max_chars=400, overlap_chars=60)]
    assert ids1 == ids2 and len(set(ids1)) == len(ids1)
    assert ids1[0].startswith("FICT-N1-001::0000::")


def test_build_chunks_y_store_metadata(tmp_path: Path) -> None:
    write_md(tmp_path, "a.md", doc_id="FICT-A", cuerpo=CUERPO_SECCIONES)
    docs, _ = load_corpus(tmp_path, POLICY)
    chunks = build_chunks(docs)
    meta = chunks[0].store_metadata()
    assert meta["doc_id"] == "FICT-A" and meta["nivel_verificacion"] == 1
    assert meta["seccion"] == "Resumen"


# ------------------------------------------------------------------ catalogo
def test_catalogo_csv_real() -> None:
    metas = load_catalog_csv(CATALOGO_CSV)
    assert len(metas) >= 5
    conpes = next(m for m in metas if m.doc_id == "REF-N1-DNP-CONPES")
    assert conpes.nivel_verificacion == 1
    assert "INVIAS" in conpes.entidades_mencionadas
    assert conpes.fecha_publicacion is None
    assert all(POLICY.url_permitida_para_nivel(str(m.url_oficial), m.nivel_verificacion) for m in metas)


def test_sync_catalogo_upsert(tmp_path: Path) -> None:
    db = tmp_path / "ficticia.duckdb"
    metas = load_catalog_csv(CATALOGO_CSV)
    assert sync_catalog(metas, db) == len(metas)
    doc = load_document(write_md(tmp_path, "a.md", doc_id="REF-N1-DNP-CONPES", titulo='"Titulo ficticio actualizado"'))
    assert sync_catalog([doc], db) == 1  # upsert: actualiza, no duplica
    with duckdb.connect(str(db)) as con:
        total = con.execute("SELECT COUNT(*) FROM catalogo_fuentes_verificadas").fetchone()[0]
        titulo, ents, estado = con.execute(
            "SELECT titulo, entidades_cubiertas, estado_auditoria FROM catalogo_fuentes_verificadas "
            "WHERE doc_id = 'REF-N1-DNP-CONPES'"
        ).fetchone()
    assert total == len(metas)
    assert titulo == "Titulo ficticio actualizado" and ents == "ANI|INVIAS" and estado == "aprobado"


def test_catalogo_csv_invalido(tmp_path: Path) -> None:
    csv_path = tmp_path / "catalogo_ficticio.csv"
    csv_path.write_text(
        "doc_id,titulo,entidad_emisora,nivel_verificacion,tipo_documento,url_oficial\n"
        "FICT-1,Titulo ficticio,X,9,conpes,https://www.dnp.gov.co\n",
        encoding="utf-8",
    )
    with pytest.raises(CorpusError, match="fila 2"):
        load_catalog_csv(csv_path)
