"""Tests del Dia 2: extractor de acero desde presupuestos de obra."""

from pathlib import Path

import duckdb
import pytest
from openpyxl import Workbook

from src.extraction.budget_parser import detect_header
from src.extraction.classifier import MaterialClassifier, load_materiales_config
from src.extraction.pipeline import run_pipeline
from src.extraction.text_utils import parse_number

CFG = load_materiales_config()
SINONIMOS = CFG["extraccion"]["sinonimos_encabezado"]
ID_CONTRATO = "CO1.PCCNTR.TEST001"


@pytest.fixture(scope="module")
def classifier() -> MaterialClassifier:
    return MaterialClassifier(CFG)


# ---------------------------------------------------------------- utilidades
@pytest.mark.parametrize(
    "raw, expected, ambiguous",
    [
        (1500, 1500.0, False),
        ("1.234,56", 1234.56, False),
        ("1,234.56", 1234.56, False),
        ("12,5", 12.5, False),
        ("$ 8.500", 8500.0, True),
        ("1.250.000", 1250000.0, False),
        ("(300)", -300.0, False),
        ("N/A", None, False),
        (None, None, False),
    ],
)
def test_parse_number(raw, expected, ambiguous):
    assert parse_number(raw) == (expected, ambiguous)


@pytest.mark.parametrize(
    "texto, subcategoria",
    [
        ("Suministro, figurado y armado de ACERO DE REFUERZO fy = 420 MPa", "ACERO_REFUERZO"),
        ("Estructura metálica para cubierta en perfiles A-36", "ACERO_ESTRUCTURAL"),
        ("Malla electrosoldada D-84 (NTC 5806)", "MALLA_ELECTROSOLDADA"),
        ("Torón de 0.6\" para postensado", "ACERO_POSTENSADO"),
        ("Concreto clase D 4000 psi", None),
        ("Señal KA365 reflectiva", None),  # 'a36' no debe coincidir dentro de 'ka365'
        ("Puerta metálica en lámina de acero cal. 18", None),  # exclusion
        ("Acero inoxidable para barandas, estructura metálica", None),  # exclusion
    ],
)
def test_classifier(classifier, texto, subcategoria):
    result = classifier.classify(texto)
    assert (result.subcategoria if result else None) == subcategoria


def test_to_tonnes(classifier):
    assert classifier.to_tonnes(125000, "Kg.") == pytest.approx(125.0)
    assert classifier.to_tonnes(12, "TON") == pytest.approx(12.0)
    assert classifier.to_tonnes(1200, "m2") is None
    assert classifier.to_tonnes(None, "kg") is None


def test_detect_header_split_in_two_rows():
    rows = [
        ["PRESUPUESTO OFICIAL", None, None, None, None, None],
        ["ITEM", "DESCRIPCION", "UNIDAD", "CANTIDAD", "VALOR", "VALOR"],
        [None, None, None, None, "UNITARIO", "TOTAL"],
        ["1.1", "Acero de refuerzo", "kg", 10, 8000, 80000],
    ]
    header = detect_header(rows, SINONIMOS, 40)
    assert header is not None
    assert header.fila == 2
    assert header.columnas == {
        "valor_unitario": 4, "valor_total": 5, "descripcion": 1,
        "cantidad": 3, "unidad": 2, "item": 0,
    }


# ---------------------------------------------------------------- end-to-end
def _build_budget(path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "PRESUPUESTO"
    ws.append(["INSTITUTO NACIONAL DE VIAS - PRESUPUESTO OFICIAL"])
    ws.append(["Proyecto: Puente vehicular de prueba"])
    ws.append([])
    ws.append(["ÍTEM", "DESCRIPCIÓN", "UND", "CANT.", "VR. UNITARIO", "VR. TOTAL"])
    ws.append(["4", "CAPÍTULO 4 - ACERO DE REFUERZO Y ESTRUCTURAS", None, None, None, None])
    ws.append(["4.1", "Acero de refuerzo fy=420 MPa (60000 psi)", "kg", 125000, 8500, 1062500000])
    ws.append(["4.2", "Acero estructural A-36 para vigas de puente", "Kg.", "30.000,5", 18000, 540009000])
    ws.append(["4.3", "Malla electrosoldada D-84", "m2", 1200, 45000, 54000000])
    ws.append(["4.4", "Acero de refuerzo grado 60 en pilas", "ton", 12, 8500, 102000])
    ws.append(["4.5", "Concreto clase C 4000 psi", "m3", 800, 950000, 760000000])
    ws.append(["4.6", "Puerta metálica en lámina de acero", "un", 4, 1200000, 4800000])
    ws.append(["4.7", "Acero de refuerzo en estribos", "kg", 2000, 9000, 99999999])

    apu = wb.create_sheet("APU 4.1")
    apu.append(["DESCRIPCION", "UNIDAD", "CANTIDAD", "VALOR UNITARIO"])
    apu.append(["Acero de refuerzo fy=420", "kg", 1.05, 6000])

    resumen = wb.create_sheet("RESUMEN")
    resumen.append(["Item", "Descripción", "Unidad", "Cantidad"])
    resumen.append(["4.1", "Acero de refuerzo fy=420 MPa (60000 psi)", "kg", 125000])
    wb.save(path)


@pytest.fixture()
def budget_dir(tmp_path: Path) -> Path:
    contrato_dir = tmp_path / "samples" / ID_CONTRATO
    contrato_dir.mkdir(parents=True)
    _build_budget(contrato_dir / "presupuesto_oficial.xlsx")
    (contrato_dir / "~$presupuesto_oficial.xlsx").write_bytes(b"lock file de Excel")
    return tmp_path / "samples"


def test_pipeline_end_to_end(budget_dir: Path, tmp_path: Path):
    db = tmp_path / "test.duckdb"
    report = tmp_path / "report.csv"
    resultados = run_pipeline(budget_dir, db, report)

    assert len(resultados) == 1  # el archivo ~$ de bloqueo se ignora
    res = resultados[0]
    assert res.error is None
    estados = {h.hoja: h.estado for h in res.hojas}
    assert estados == {"PRESUPUESTO": "procesada", "APU 4.1": "omitida_apu", "RESUMEN": "procesada"}

    by_row = {(i.hoja, i.codigo_item): i for i in res.items}
    assert ("PRESUPUESTO", "4") not in by_row  # titulo de capitulo sin cantidad ni unidad
    assert ("PRESUPUESTO", "4.5") not in by_row  # concreto
    assert ("PRESUPUESTO", "4.6") not in by_row  # exclusion

    refuerzo = by_row[("PRESUPUESTO", "4.1")]
    assert refuerzo.toneladas_normalizadas == pytest.approx(125.0)
    assert refuerzo.precio_implicito_cop_por_kg == pytest.approx(8500.0)
    assert refuerzo.alertas == []
    assert refuerzo.confianza_extraccion == pytest.approx(0.9)

    estructural = by_row[("PRESUPUESTO", "4.2")]
    assert estructural.subcategoria_material == "ACERO_ESTRUCTURAL"
    assert estructural.toneladas_normalizadas == pytest.approx(30.0005)

    malla = by_row[("PRESUPUESTO", "4.3")]
    assert malla.toneladas_normalizadas is None
    assert "unidad_no_masica:m2" in malla.alertas

    pilas = by_row[("PRESUPUESTO", "4.4")]
    assert "precio_sugiere_unidad_kg" in pilas.alertas
    assert pilas.confianza_extraccion < 0.9

    estribos = by_row[("PRESUPUESTO", "4.7")]
    assert "total_inconsistente_con_cantidad_x_unitario" in estribos.alertas

    duplicado = by_row[("RESUMEN", "4.1")]
    assert duplicado.toneladas_normalizadas is None
    assert any(a.startswith("duplicado_de:PRESUPUESTO!fila6") for a in duplicado.alertas)

    # 125 + 30.0005 + 12 + 2 (la malla en m2 y el duplicado no suman)
    assert res.toneladas_totales == pytest.approx(169.0005)

    with duckdb.connect(str(db)) as con:
        n_items, toneladas = con.execute(
            "SELECT COUNT(*), SUM(toneladas_normalizadas) FROM secop_items_materiales"
        ).fetchone()
        log = con.execute(
            "SELECT estado, hojas_omitidas_apu, contrato_en_secop_raw FROM extraccion_archivos_log"
        ).fetchone()
    assert n_items == len(res.items)
    assert toneladas == pytest.approx(169.0005)
    assert log == ("ok", 1, False)
    assert report.exists()


def test_pipeline_is_idempotent(budget_dir: Path, tmp_path: Path):
    db = tmp_path / "idem.duckdb"
    run_pipeline(budget_dir, db, None)
    run_pipeline(budget_dir, db, None)
    with duckdb.connect(str(db)) as con:
        assert con.execute("SELECT COUNT(*) FROM secop_items_materiales").fetchone()[0] == 6
        assert con.execute("SELECT COUNT(*) FROM extraccion_archivos_log").fetchone()[0] == 1


def test_corrupt_file_is_logged_not_raised(tmp_path: Path):
    d = tmp_path / "s" / ID_CONTRATO
    d.mkdir(parents=True)
    (d / "roto.xlsx").write_bytes(b"esto no es un excel")
    res = run_pipeline(tmp_path / "s", tmp_path / "c.duckdb", None)
    assert res[0].error is not None
