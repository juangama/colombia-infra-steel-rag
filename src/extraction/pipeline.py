"""Pipeline del Dia 2: extrae items de acero de presupuestos descargados de SECOP II.

Convencion de carpetas (los anexos se descargan manualmente desde community.secop.gov.co):

    data/secop_samples/<id_contrato>/<archivo>.xlsx|.xls|.pdf

El nombre de la carpeta debe ser el `id_contrato` (ej. CO1.PCCNTR.9496559) para poder
cruzar con `secop_contratos_raw`.

Uso:
    python -m src.extraction.pipeline                     # procesa data/secop_samples
    python -m src.extraction.pipeline --input otra/ruta --no-db
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd
from src.extraction.budget_parser import mark_cross_sheet_duplicates, parse_sheet
from src.common.paths import PROCESSED_DIR, SAMPLES_DIR, duckdb_path
from src.extraction.classifier import MaterialClassifier, load_materiales_config
from src.extraction.schemas import ResultadoArchivo
from src.extraction.table_reader import SUPPORTED_EXTENSIONS, file_sha256, read_tables

DEFAULT_INPUT_DIR = SAMPLES_DIR
DEFAULT_DB_PATH = duckdb_path()
DEFAULT_REPORT_CSV = PROCESSED_DIR / "secop_items_acero.csv"


def extract_file(
    path: Path,
    id_contrato: str,
    classifier: MaterialClassifier,
    extraccion_cfg: dict[str, Any],
) -> ResultadoArchivo:
    hash_archivo = file_sha256(path)
    resultado = ResultadoArchivo(id_contrato=id_contrato, archivo_origen=path.name, hash_archivo=hash_archivo)
    try:
        sheets, metodo = read_tables(path)
    except Exception as exc:  # archivos corruptos, protegidos o PDF sin Docling
        resultado.error = f"{type(exc).__name__}: {exc}"
        return resultado

    for sheet_name, rows in sheets.items():
        hoja, items = parse_sheet(
            sheet_name,
            rows,
            classifier=classifier,
            extraccion_cfg=extraccion_cfg,
            id_contrato=id_contrato,
            archivo_origen=path.name,
            hash_archivo=hash_archivo,
            metodo=metodo,
        )
        resultado.hojas.append(hoja)
        resultado.items.extend(items)
    mark_cross_sheet_duplicates(resultado.items)
    return resultado


def discover_files(input_dir: Path) -> list[tuple[str, Path]]:
    found: list[tuple[str, Path]] = []
    if not input_dir.exists():
        return found
    # Carpetas que empiezan por '_' (ej. _multilote) requieren asignacion manual al contrato.
    for contrato_dir in sorted(p for p in input_dir.iterdir() if p.is_dir() and not p.name.startswith("_")):
        for f in sorted(contrato_dir.rglob("*")):
            if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS and not f.name.startswith("~$"):
                found.append((contrato_dir.name, f))
    return found


def items_dataframe(resultados: list[ResultadoArchivo]) -> pd.DataFrame:
    rows = []
    for res in resultados:
        for item in res.items:
            d = item.model_dump()
            d["alertas"] = "|".join(item.alertas)
            rows.append(d)
    return pd.DataFrame(rows)


def save_to_duckdb(resultados: list[ResultadoArchivo], db_path: Path) -> None:
    from src.db.init_duckdb import init_database

    init_database(db_path, verbose=False)  # garantiza esquema y migraciones del Dia 2
    df = items_dataframe(resultados)
    with duckdb.connect(str(db_path)) as con:
        contratos = {r[0] for r in con.execute("SELECT id_contrato FROM secop_contratos_raw").fetchall()}
        con.execute("BEGIN TRANSACTION")
        for res in resultados:
            # Reprocesar un archivo reemplaza por completo sus items anteriores.
            con.execute(
                "DELETE FROM secop_items_materiales WHERE id_contrato = ? AND archivo_origen = ?",
                [res.id_contrato, res.archivo_origen],
            )
            estados = [h.estado for h in res.hojas]
            con.execute(
                """
                INSERT OR REPLACE INTO extraccion_archivos_log (
                    hash_archivo, id_contrato, archivo_origen, estado, error,
                    hojas_procesadas, hojas_omitidas_apu, hojas_sin_encabezado,
                    items_material, toneladas_totales, contrato_en_secop_raw
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    res.hash_archivo, res.id_contrato, res.archivo_origen,
                    "error" if res.error else "ok", res.error,
                    estados.count("procesada"), estados.count("omitida_apu"),
                    estados.count("sin_encabezado"), len(res.items),
                    res.toneladas_totales, res.id_contrato in contratos,
                ],
            )
        if not df.empty:
            con.register("df_items_tmp", df)
            con.execute(
                """
                INSERT OR REPLACE INTO secop_items_materiales (
                    id_item, id_contrato, archivo_origen, ubicacion_en_archivo,
                    material_objetivo, subcategoria_material, descripcion_item_original,
                    cantidad_original, unidad_original, toneladas_normalizadas,
                    metodo_extraccion, confianza_extraccion, hash_archivo, codigo_item,
                    palabra_clave_detectada, valor_unitario_cop, valor_total_cop,
                    precio_implicito_cop_por_kg, alertas
                )
                SELECT
                    id_item, id_contrato, archivo_origen, ubicacion_en_archivo,
                    material_objetivo, subcategoria_material, descripcion_item_original,
                    cantidad_original, unidad_original, toneladas_normalizadas,
                    metodo_extraccion, confianza_extraccion, hash_archivo, codigo_item,
                    palabra_clave_detectada, valor_unitario_cop, valor_total_cop,
                    precio_implicito_cop_por_kg, alertas
                FROM df_items_tmp
                """
            )
        con.execute("COMMIT")


def run_pipeline(
    input_dir: Path = DEFAULT_INPUT_DIR,
    db_path: Path | None = DEFAULT_DB_PATH,
    report_csv: Path | None = DEFAULT_REPORT_CSV,
) -> list[ResultadoArchivo]:
    cfg = load_materiales_config()
    classifier = MaterialClassifier(cfg)
    files = discover_files(input_dir)
    if not files:
        print(f"[WARN] No hay archivos en {input_dir}/<id_contrato>/ (.xlsx, .xls, .pdf).")
        return []

    resultados = []
    for id_contrato, path in files:
        res = extract_file(path, id_contrato, classifier, cfg["extraccion"])
        resultados.append(res)
        if res.error:
            print(f"[ERROR] {id_contrato}/{path.name}: {res.error}")
            continue
        alertados = sum(1 for i in res.items if i.alertas)
        print(
            f"[OK] {id_contrato}/{path.name}: {len(res.items)} items de acero, "
            f"{res.toneladas_totales:,.1f} t, {alertados} con alertas, "
            f"hojas={[f'{h.hoja}:{h.estado}' for h in res.hojas]}"
        )

    if db_path is not None:
        save_to_duckdb(resultados, db_path)
        print(f"[OK] Resultados guardados en {db_path}")
    if report_csv is not None:
        df = items_dataframe(resultados)
        report_csv.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(report_csv, index=False, encoding="utf-8-sig")
        print(f"[OK] Reporte de items exportado a {report_csv}")
    return resultados


def main() -> None:
    parser = argparse.ArgumentParser(description="Extractor de acero desde presupuestos SECOP II")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT_DIR)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--no-db", action="store_true", help="No escribir en DuckDB")
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT_CSV)
    args = parser.parse_args()
    run_pipeline(args.input, None if args.no_db else args.db, args.report)


if __name__ == "__main__":
    main()
