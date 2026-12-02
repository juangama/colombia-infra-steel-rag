"""Cliente de consulta a SECOP II via API Socrata de Datos Abiertos Colombia (datos.gov.co).

Extrae contratos de obra civil para entidades prioritarias de infraestructura y los guarda en DuckDB.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd
import requests
import yaml
from dotenv import load_dotenv

load_dotenv()

CONFIG_PATH = Path("config/secop_config.yaml")
DB_PATH = Path(os.getenv("DUCKDB_PATH", "data/processed/infraestructura_colombia.duckdb"))


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_soql_query(
    nombre_entidad: str,
    fecha_desde: str,
    valor_minimo: int,
    limit: int,
) -> dict[str, str]:
    """Construye filtros SoQL para SECOP II - Contratos Electronicos."""
    where_clause = (
        f"upper(nombre_entidad) like '%{nombre_entidad.upper()}%' "
        f"AND fecha_de_firma >= '{fecha_desde}T00:00:00.000' "
        f"AND valor_del_contrato >= {valor_minimo}"
    )
    return {
        "$where": where_clause,
        "$order": "valor_del_contrato DESC",
        "$limit": str(limit),
    }


def is_infrastructure_work(objeto: str, keywords: list[str]) -> bool:
    text = (objeto or "").lower()
    return any(kw.lower() in text for kw in keywords)


def fetch_contracts_for_entity(
    base_url: str,
    dataset_id: str,
    entidad_codigo: str,
    nombre_busqueda: str,
    fecha_desde: str,
    valor_minimo: int,
    limit: int,
    keywords: list[str],
    timeout: int = 30,
) -> list[dict[str, Any]]:
    endpoint = f"{base_url.rstrip('/')}/{dataset_id}.json"
    params = build_soql_query(nombre_busqueda, fecha_desde, valor_minimo, limit)
    headers = {"Accept": "application/json"}
    app_token = os.getenv("SOCRATA_APP_TOKEN", "").strip()
    if app_token:
        headers["X-App-Token"] = app_token

    response = requests.get(endpoint, params=params, headers=headers, timeout=timeout)
    response.raise_for_status()
    raw_rows = response.json()

    normalized: list[dict[str, Any]] = []
    for row in raw_rows:
        objeto = row.get("descripcion_del_proceso") or row.get("objeto_del_contrato") or ""
        tipo_contrato = row.get("tipo_de_contrato") or ""
        if "obra" not in tipo_contrato.lower() and not is_infrastructure_work(objeto, keywords):
            continue

        url_raw = row.get("urlproceso")
        url_proceso = url_raw.get("url", "") if isinstance(url_raw, dict) else str(url_raw or "")

        try:
            valor = float(row.get("valor_del_contrato") or 0.0)
        except (TypeError, ValueError):
            valor = 0.0

        normalized.append(
            {
                "id_contrato": str(row.get("id_contrato") or row.get("referencia_del_contrato") or ""),
                "referencia_proceso": str(row.get("proceso_de_compra") or row.get("referencia_del_contrato") or ""),
                "entidad_codigo": entidad_codigo,
                "nombre_entidad": str(row.get("nombre_entidad") or ""),
                "departamento": str(row.get("departamento") or ""),
                "ciudad": str(row.get("ciudad") or ""),
                "estado_contrato": str(row.get("estado_contrato") or ""),
                "tipo_contrato": tipo_contrato,
                "objeto_contrato": objeto,
                "valor_contrato_cop": valor,
                "fecha_firma": str(row.get("fecha_de_firma") or "")[:10],
                "fecha_inicio": str(row.get("fecha_de_inicio_del_contrato") or "")[:10],
                "fecha_fin": str(row.get("fecha_de_fin_del_contrato") or "")[:10],
                "url_proceso": url_proceso,
            }
        )
    return [r for r in normalized if r["id_contrato"]]


def save_to_duckdb(records: list[dict[str, Any]], db_path: Path = DB_PATH) -> int:
    if not records:
        return 0
    df = pd.DataFrame(records).drop_duplicates(subset=["id_contrato"])
    with duckdb.connect(str(db_path)) as con:
        con.register("df_secop_tmp", df)
        con.execute(
            """
            INSERT OR REPLACE INTO secop_contratos_raw (
                id_contrato, referencia_proceso, entidad_codigo, nombre_entidad,
                departamento, ciudad, estado_contrato, tipo_contrato,
                objeto_contrato, valor_contrato_cop, fecha_firma,
                fecha_inicio, fecha_fin, url_proceso
            )
            SELECT
                id_contrato, referencia_proceso, entidad_codigo, nombre_entidad,
                departamento, ciudad, estado_contrato, tipo_contrato,
                objeto_contrato, valor_contrato_cop, fecha_firma,
                fecha_inicio, fecha_fin, url_proceso
            FROM df_secop_tmp;
            """
        )
    return len(df)


def run_secop_ingestion() -> None:
    cfg = load_config()
    socrata = cfg["socrata"]
    filtros = cfg["filtros_mvp"]
    all_records: list[dict[str, Any]] = []

    for ent in cfg["entidades_prioritarias"]:
        codigo = ent["codigo"]
        nombre = ent["nombre_busqueda"]
        print(f"[INFO] Consultando SECOP II para {codigo} ({nombre})...")
        try:
            rows = fetch_contracts_for_entity(
                base_url=socrata["base_url"],
                dataset_id=socrata["datasets"]["secop2_contratos"],
                entidad_codigo=codigo,
                nombre_busqueda=nombre,
                fecha_desde=filtros["fecha_firma_desde"],
                valor_minimo=int(filtros["valor_minimo_cop"]),
                limit=int(socrata["limite_por_entidad"]),
                keywords=filtros["palabras_clave_objeto"],
                timeout=int(socrata["timeout_segundos"]),
            )
            print(f"  -> {len(rows)} contratos de obra/infraestructura filtrados.")
            all_records.extend(rows)
        except requests.RequestException as exc:
            print(f"  [WARN] Error consultando {codigo}: {exc}")

    saved = save_to_duckdb(all_records)
    out_csv = Path("data/processed/secop_contratos_dia1.csv")
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    if all_records:
        pd.DataFrame(all_records).drop_duplicates(subset=["id_contrato"]).to_csv(
            out_csv, index=False, encoding="utf-8-sig"
        )
        print(f"[OK] Guardados {saved} contratos en DuckDB y exportados a {out_csv}")
    else:
        print("[WARN] No se recuperaron contratos. Verifica conectividad y dataset_id en config/secop_config.yaml.")


if __name__ == "__main__":
    run_secop_ingestion()
