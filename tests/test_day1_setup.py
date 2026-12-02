"""Tests unitarios basicos del Dia 1 para colombia-infra-steel-rag."""

from pathlib import Path
import duckdb
import yaml

from src.db.init_duckdb import init_database
from src.ingestion.secop_api_client import build_soql_query, is_infrastructure_work


CONFIG_DIR = Path("config")


def test_yaml_configs_load_correctly():
    expected_files = [
        "fuentes_permitidas.yaml",
        "materiales_config.yaml",
        "secop_config.yaml",
    ]
    for filename in expected_files:
        path = CONFIG_DIR / filename
        assert path.exists(), f"Falta archivo de configuracion: {path}"
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        assert isinstance(data, dict) and data, f"YAML vacio o invalido: {filename}"

    with (CONFIG_DIR / "materiales_config.yaml").open("r", encoding="utf-8") as f:
        mat_cfg = yaml.safe_load(f)
    assert mat_cfg["materiales_objetivo"]["acero"]["activo"] is True

    with (CONFIG_DIR / "secop_config.yaml").open("r", encoding="utf-8") as f:
        secop_cfg = yaml.safe_load(f)
    assert "socrata" in secop_cfg and "entidades_prioritarias" in secop_cfg


def test_init_database_creates_schema_in_temp_duckdb(tmp_path: Path):
    temp_db = tmp_path / "test_infra.duckdb"
    result_path = init_database(temp_db)
    assert result_path == temp_db
    assert temp_db.exists()

    expected_objects = {
        "catalogo_fuentes_verificadas",
        "proyectos_maestro",
        "historico_presupuesto",
        "secop_contratos_raw",
        "secop_items_materiales",
        "secop_demanda_acero",
        "ratios_parametros_acero",
        "vw_resumen_demanda_regional",
    }

    with duckdb.connect(str(temp_db)) as con:
        tables = {row[0] for row in con.execute("SHOW TABLES").fetchall()}
        assert expected_objects.issubset(tables)

        view_rows = con.execute("SELECT * FROM vw_resumen_demanda_regional").fetchall()
        assert view_rows == []


def test_is_infrastructure_work():
    keywords = ["obra", "construccion", "puente", "aeropuerto"]
    assert is_infrastructure_work("Construccion de puente vehicular en via nacional", keywords) is True
    assert is_infrastructure_work("OBRA civil de mejoramiento vial", keywords) is True
    assert is_infrastructure_work("Suministro de papeleria de oficina", keywords) is False
    assert is_infrastructure_work("", keywords) is False


def test_build_soql_query():
    params = build_soql_query(
        nombre_entidad="INVIAS",
        fecha_desde="2024-01-01",
        valor_minimo=1000000000,
        limit=50,
    )
    assert "$where" in params
    assert "upper(nombre_entidad) like '%INVIAS%'" in params["$where"]
    assert "fecha_de_firma >= '2024-01-01T00:00:00.000'" in params["$where"]
    assert "valor_del_contrato >= 1000000000" in params["$where"]
    assert params["$order"] == "valor_del_contrato DESC"
    assert params["$limit"] == "50"
