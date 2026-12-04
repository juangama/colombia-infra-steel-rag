"""Cliente de SECOP II (Contratos Electronicos) via API Socrata de datos.gov.co.

Cambios del Dia 2 (correcciones de la revision de arquitectura):
- Filtra por NIT de la entidad (antes: LIKE sobre el nombre, fragil e incompleto).
- Pagina con $offset (antes: corte silencioso en 100 registros por entidad).
- Clasifica `rol_en_obra` (obra / interventoria / consultoria / otro) en lugar de descartar
  contratos: los ratios de acero solo deben aplicarse a `rol_en_obra = 'obra'`.
- Guarda un snapshot inmutable por corrida en data/raw/secop_contratos/ (linaje).
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd
import requests
import yaml

from src.common.paths import CONFIG_DIR, DATA_DIR, PROCESSED_DIR, duckdb_path
from src.common.socrata import SocrataClient, soql_quote
from src.extraction.text_utils import normalize_text

CONFIG_PATH = CONFIG_DIR / "secop_config.yaml"


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_where(nit_entidad: str, fecha_desde: str, valor_minimo: int) -> str:
    """Filtro SoQL para SECOP II - Contratos Electronicos (jbjy-vk9h)."""
    return (
        f"nit_entidad = {soql_quote(nit_entidad)} "
        f"AND fecha_de_firma >= {soql_quote(fecha_desde + 'T00:00:00.000')} "
        f"AND valor_del_contrato >= {int(valor_minimo)}"
    )


def is_infrastructure_work(objeto: str, keywords: list[str]) -> bool:
    text = normalize_text(objeto)
    return any(normalize_text(kw) in text for kw in keywords)


def classify_rol_en_obra(tipo_contrato: str, objeto: str) -> str:
    """Rol del contrato respecto a la obra fisica. Evita doble conteo obra + interventoria."""
    tipo = normalize_text(tipo_contrato)
    obj = normalize_text(objeto)
    if "interventor" in tipo or obj.startswith("interventor"):
        return "interventoria"
    if "consultor" in tipo or obj.startswith(("estudios y disenos", "consultoria")):
        return "consultoria"
    if tipo == "obra":
        return "obra"
    if "suministro" in tipo or "compraventa" in tipo:
        return "suministro"
    return "otro"


def normalize_row(row: dict[str, Any], entidad_codigo: str) -> dict[str, Any]:
    objeto = row.get("descripcion_del_proceso") or row.get("objeto_del_contrato") or ""
    tipo_contrato = row.get("tipo_de_contrato") or ""
    url_raw = row.get("urlproceso")
    url_proceso = url_raw.get("url", "") if isinstance(url_raw, dict) else str(url_raw or "")
    try:
        valor = float(row.get("valor_del_contrato") or 0.0)
    except (TypeError, ValueError):
        valor = 0.0
    return {
        "id_contrato": str(row.get("id_contrato") or ""),
        "referencia_proceso": str(row.get("proceso_de_compra") or ""),
        "entidad_codigo": entidad_codigo,
        "nit_entidad": str(row.get("nit_entidad") or ""),
        "nombre_entidad": str(row.get("nombre_entidad") or ""),
        # Ojo: departamento/ciudad son la SEDE de la entidad, no el sitio de la obra.
        "departamento": str(row.get("departamento") or ""),
        "ciudad": str(row.get("ciudad") or ""),
        "estado_contrato": str(row.get("estado_contrato") or ""),
        "tipo_contrato": tipo_contrato,
        "rol_en_obra": classify_rol_en_obra(tipo_contrato, objeto),
        "objeto_contrato": objeto,
        "valor_contrato_cop": valor,
        "fecha_firma": str(row.get("fecha_de_firma") or "")[:10],
        "fecha_inicio": str(row.get("fecha_de_inicio_del_contrato") or "")[:10],
        "fecha_fin": str(row.get("fecha_de_fin_del_contrato") or "")[:10],
        "url_proceso": url_proceso,
    }


def fetch_contracts_for_entity(
    client: SocrataClient,
    dataset_id: str,
    entidad_codigo: str,
    nit: str,
    fecha_desde: str,
    valor_minimo: int,
    max_rows: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Devuelve (filas_normalizadas, filas_crudas)."""
    raw = list(client.iter_rows(dataset_id, build_where(nit, fecha_desde, valor_minimo), max_rows=max_rows))
    if len(raw) >= max_rows:
        print(f"  [WARN] {entidad_codigo}: se alcanzo el tope de {max_rows} registros; puede haber mas.")
    rows = [normalize_row(r, entidad_codigo) for r in raw]
    return [r for r in rows if r["id_contrato"]], raw


def save_to_duckdb(records: list[dict[str, Any]], db_path: Path | None = None) -> int:
    if not records:
        return 0
    from src.db.init_duckdb import init_database

    db_path = db_path or duckdb_path()
    init_database(db_path, verbose=False)
    df = pd.DataFrame(records).drop_duplicates(subset=["id_contrato"])
    cols = list(df.columns)
    with duckdb.connect(str(db_path)) as con:
        con.register("df_secop_tmp", df)
        con.execute(
            f"INSERT OR REPLACE INTO secop_contratos_raw ({', '.join(cols)}) "
            f"SELECT {', '.join(cols)} FROM df_secop_tmp"
        )
    return len(df)


def save_raw_snapshot(raw_rows: list[dict[str, Any]], run_id: str) -> Path:
    out = DATA_DIR / "raw" / "secop_contratos" / f"{run_id}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(raw_rows).to_json(out, orient="records", lines=True, force_ascii=False)
    return out


def run_secop_ingestion() -> None:
    cfg = load_config()
    soc = cfg["socrata"]
    filtros = cfg["filtros_mvp"]
    client = SocrataClient(
        base_url=soc["base_url"], timeout=int(soc["timeout_segundos"]),
        retries=int(soc.get("reintentos", 5)), page_size=int(soc.get("tamano_pagina", 1000)),
    )
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    all_records: list[dict[str, Any]] = []
    all_raw: list[dict[str, Any]] = []

    for ent in cfg["entidades_prioritarias"]:
        print(f"[INFO] Consultando SECOP II para {ent['codigo']} (NIT {ent['nit']})...")
        try:
            rows, raw = fetch_contracts_for_entity(
                client, soc["datasets"]["secop2_contratos"], ent["codigo"], ent["nit"],
                filtros["fecha_firma_desde"], int(filtros["valor_minimo_cop"]),
                int(soc.get("max_registros_por_entidad", 20000)),
            )
        except requests.RequestException as exc:
            print(f"  [WARN] Error consultando {ent['codigo']}: {exc}")
            continue
        roles = pd.Series([r["rol_en_obra"] for r in rows]).value_counts().to_dict() if rows else {}
        print(f"  -> {len(rows)} contratos. Por rol: {roles}")
        all_records.extend(rows)
        all_raw.extend(raw)

    if not all_records:
        print("[WARN] No se recuperaron contratos. Verifica conectividad y NIT en config/secop_config.yaml.")
        return
    snap = save_raw_snapshot(all_raw, run_id)
    saved = save_to_duckdb(all_records)
    out_csv = PROCESSED_DIR / "secop_contratos.csv"
    pd.DataFrame(all_records).drop_duplicates(subset=["id_contrato"]).to_csv(out_csv, index=False, encoding="utf-8-sig")
    print(f"[OK] {saved} contratos en DuckDB, snapshot crudo en {snap}, CSV en {out_csv}")


if __name__ == "__main__":
    run_secop_ingestion()
