"""Lectura de archivos de presupuesto a una representacion comun: {hoja: [filas]}.

- .xlsx / .xlsm -> openpyxl (valores calculados, no formulas).
- .xls          -> xlrd (formato antiguo, muy comun en anexos de SECOP).
- .pdf          -> Docling (opcional: dependencia pesada; se importa solo si se usa).
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

Rows = list[list[Any]]
SUPPORTED_EXTENSIONS = {".xlsx", ".xlsm", ".xls", ".pdf"}


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_xlsx(path: Path) -> dict[str, Rows]:
    from openpyxl import load_workbook

    # data_only=True devuelve el ultimo valor calculado por Excel. Si el archivo fue generado
    # por software que no guarda valores en cache, las celdas con formula llegan como None.
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        return {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}
    finally:
        wb.close()


def read_xls(path: Path) -> dict[str, Rows]:
    import xlrd

    book = xlrd.open_workbook(str(path))
    return {
        sheet.name: [sheet.row_values(i) for i in range(sheet.nrows)] for sheet in book.sheets()
    }


def read_pdf(path: Path) -> dict[str, Rows]:
    """Extrae tablas de un PDF con Docling. Cada tabla se trata como una 'hoja'."""
    try:
        from docling.document_converter import DocumentConverter
    except ImportError as exc:  # pragma: no cover - depende del entorno
        raise RuntimeError(
            "Docling no esta instalado. Instala `docling` para procesar PDF "
            "o convierte el anexo a Excel."
        ) from exc

    result = DocumentConverter().convert(str(path))
    sheets: dict[str, Rows] = {}
    for idx, table in enumerate(result.document.tables, start=1):
        df = table.export_to_dataframe()
        rows: Rows = [list(map(str, df.columns))] + df.astype(object).values.tolist()
        sheets[f"pdf_tabla_{idx}"] = rows
    return sheets


def read_tables(path: Path) -> tuple[dict[str, Rows], str]:
    """Devuelve ({hoja: filas}, metodo_extraccion)."""
    ext = path.suffix.lower()
    if ext in {".xlsx", ".xlsm"}:
        return read_xlsx(path), "excel_openpyxl"
    if ext == ".xls":
        return read_xls(path), "excel_xlrd"
    if ext == ".pdf":
        return read_pdf(path), "pdf_docling"
    raise ValueError(f"Extension no soportada: {ext}")
