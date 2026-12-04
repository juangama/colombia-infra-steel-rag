"""Inicializa la base de datos analitica DuckDB para el MVP de Infraestructura y Acero."""

from pathlib import Path

import duckdb

from src.common.paths import duckdb_path

DEFAULT_DB_PATH = duckdb_path()

DDL_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS catalogo_fuentes_verificadas (
        doc_id VARCHAR PRIMARY KEY,
        titulo VARCHAR NOT NULL,
        entidad_emisora VARCHAR,
        nivel_verificacion INTEGER CHECK (nivel_verificacion IN (1, 2, 3)),
        categoria_fuente VARCHAR,
        tipo_documento VARCHAR,
        entidades_cubiertas VARCHAR,
        fecha_publicacion DATE,
        fecha_ingesta DATE,
        url_oficial VARCHAR,
        estado_auditoria VARCHAR DEFAULT 'pendiente_ingesta',
        observaciones VARCHAR
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS proyectos_maestro (
        id_proyecto VARCHAR PRIMARY KEY,
        tipo_id VARCHAR,
        nombre_proyecto VARCHAR NOT NULL,
        entidad_responsable VARCHAR,
        modalidad VARCHAR,
        tipologia_obra VARCHAR,
        macroregion VARCHAR,
        departamento VARCHAR,
        municipio VARCHAR,
        cod_divipola VARCHAR,
        latitud DOUBLE,
        longitud DOUBLE,
        es_corredor_multidepartamental VARCHAR,
        pct_tramo_departamento DOUBLE,
        estado_actual VARCHAR,
        nivel_certidumbre VARCHAR,
        aval_fiscal_conpes VARCHAR,
        doc_conpes_asociado VARCHAR,
        capex_obra_civil_cop DOUBLE,
        anio_base_capex INTEGER,
        fecha_inicio_preconstruccion_aaaamm VARCHAR,
        fecha_inicio_obra_fisica_aaaamm VARCHAR,
        duracion_obra_meses INTEGER,
        fecha_fin_obra_estimada_aaaamm VARCHAR,
        mencionado_en_cci VARCHAR,
        vocero_cci VARCHAR,
        doc_id_fuente_primaria VARCHAR,
        doc_id_fuente_secundaria VARCHAR,
        notas_validacion VARCHAR
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS historico_presupuesto (
        anio INTEGER NOT NULL,
        pnd_gobierno VARCHAR,
        sector_presupuestal VARCHAR NOT NULL,
        apropiacion_pgn_cop_nominal DOUBLE,
        compromiso_pte_cop_nominal DOUBLE,
        ejecucion_obligacion_pte_cop_nominal DOUBLE,
        pct_ejecucion_real DOUBLE,
        inversion_obras_civiles_iioc_dane DOUBLE,
        variacion_anual_iioc_pct DOUBLE,
        indice_iccp_dane_base DOUBLE,
        ejecucion_cop_constantes_2026 DOUBLE,
        participacion_pib_pct DOUBLE,
        monto_conpes_aprobado_anio_cop DOUBLE,
        doc_id_fuente VARCHAR,
        notas VARCHAR,
        PRIMARY KEY (anio, sector_presupuestal)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS secop_contratos_raw (
        id_contrato VARCHAR PRIMARY KEY,
        referencia_proceso VARCHAR,
        entidad_codigo VARCHAR,
        nombre_entidad VARCHAR,
        departamento VARCHAR,
        ciudad VARCHAR,
        estado_contrato VARCHAR,
        tipo_contrato VARCHAR,
        objeto_contrato VARCHAR,
        valor_contrato_cop DOUBLE,
        fecha_firma VARCHAR,
        fecha_inicio VARCHAR,
        fecha_fin VARCHAR,
        url_proceso VARCHAR,
        fecha_extraccion_utc TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS secop_items_materiales (
        id_item VARCHAR PRIMARY KEY,
        id_contrato VARCHAR,
        id_proyecto VARCHAR,
        archivo_origen VARCHAR,
        ubicacion_en_archivo VARCHAR,
        material_objetivo VARCHAR DEFAULT 'acero',
        subcategoria_material VARCHAR,
        descripcion_item_original VARCHAR,
        cantidad_original DOUBLE,
        unidad_original VARCHAR,
        toneladas_normalizadas DOUBLE,
        metodo_extraccion VARCHAR,
        confianza_extraccion DOUBLE,
        fecha_extraccion_utc TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS secop_demanda_acero (
        id_registro VARCHAR PRIMARY KEY,
        id_proyecto VARCHAR,
        id_proceso_secop VARCHAR,
        plataforma_secop VARCHAR,
        entidad_contratante VARCHAR,
        objeto_contrato VARCHAR,
        estado_contrato VARCHAR,
        valor_contrato_total_cop DOUBLE,
        valor_obra_civil_neto_cop DOUBLE,
        fecha_inicio_contrato_aaaamm VARCHAR,
        plazo_meses INTEGER,
        metodo_estimacion_acero VARCHAR,
        tipos_acero_incluidos VARCHAR,
        toneladas_totales_acero DOUBLE,
        anio_inicio_consumo INTEGER,
        duracion_consumo_anios DOUBLE,
        ton_2027 DOUBLE,
        ton_2028 DOUBLE,
        ton_2029 DOUBLE,
        ton_2030 DOUBLE,
        ton_2031 DOUBLE,
        ton_total_3_anios DOUBLE,
        ton_total_5_anios DOUBLE,
        url_secop VARCHAR,
        doc_id_fuente VARCHAR,
        notas_calculo VARCHAR
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS ratios_parametros_acero (
        id_ratio VARCHAR PRIMARY KEY,
        tipologia_obra VARCHAR,
        subtipo_obra VARCHAR,
        unidad_parametro VARCHAR,
        ton_acero_por_mil_millones_cop DOUBLE,
        ton_acero_por_unidad_fisica DOUBLE,
        anio_base_cop INTEGER,
        perfil_curva_s_anual VARCHAR,
        pct_acero_refuerzo DOUBLE,
        pct_acero_estructural DOUBLE,
        fuente_calibracion VARCHAR,
        nivel_verificacion INTEGER,
        fecha_vigencia VARCHAR,
        notas_tecnicas VARCHAR
    );
    """,
    # --- Dia 2: columnas de trazabilidad y calidad del extractor (migracion idempotente) ---
    "ALTER TABLE secop_items_materiales ADD COLUMN IF NOT EXISTS hash_archivo VARCHAR;",
    "ALTER TABLE secop_items_materiales ADD COLUMN IF NOT EXISTS codigo_item VARCHAR;",
    "ALTER TABLE secop_items_materiales ADD COLUMN IF NOT EXISTS palabra_clave_detectada VARCHAR;",
    "ALTER TABLE secop_items_materiales ADD COLUMN IF NOT EXISTS valor_unitario_cop DOUBLE;",
    "ALTER TABLE secop_items_materiales ADD COLUMN IF NOT EXISTS valor_total_cop DOUBLE;",
    "ALTER TABLE secop_items_materiales ADD COLUMN IF NOT EXISTS precio_implicito_cop_por_kg DOUBLE;",
    "ALTER TABLE secop_items_materiales ADD COLUMN IF NOT EXISTS alertas VARCHAR;",
    """
    CREATE TABLE IF NOT EXISTS extraccion_archivos_log (
        hash_archivo VARCHAR,
        id_contrato VARCHAR,
        archivo_origen VARCHAR,
        estado VARCHAR,
        error VARCHAR,
        hojas_procesadas INTEGER,
        hojas_omitidas_apu INTEGER,
        hojas_sin_encabezado INTEGER,
        items_material INTEGER,
        toneladas_totales DOUBLE,
        contrato_en_secop_raw BOOLEAN,
        fecha_proceso_utc TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (id_contrato, archivo_origen)
    );
    """,
    # --- Flujo A: regiones del documento en el catalogo ---
    "ALTER TABLE catalogo_fuentes_verificadas ADD COLUMN IF NOT EXISTS regiones VARCHAR;",
    # --- Dia 3: ingesta por NIT y adquisicion de documentos ---
    "ALTER TABLE secop_contratos_raw ADD COLUMN IF NOT EXISTS nit_entidad VARCHAR;",
    "ALTER TABLE secop_contratos_raw ADD COLUMN IF NOT EXISTS rol_en_obra VARCHAR;",
    """
    CREATE TABLE IF NOT EXISTS secop_documentos_indice (
        id_documento VARCHAR PRIMARY KEY,
        proceso VARCHAR NOT NULL,
        id_contrato_documento VARCHAR,
        nombre_archivo VARCHAR,
        extension VARCHAR,
        tamano_bytes BIGINT,
        fecha_carga TIMESTAMP,
        url_descarga VARCHAR,
        dataset_origen VARCHAR,
        categoria_documento VARCHAR,
        puntaje_presupuesto DOUBLE,
        lote VARCHAR,
        fecha_indexacion_utc TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS secop_descargas (
        id_documento VARCHAR PRIMARY KEY,
        proceso VARCHAR,
        estado VARCHAR,
        http_status INTEGER,
        ruta_local VARCHAR,
        sha256 VARCHAR,
        bytes_descargados BIGINT,
        detalle VARCHAR,
        fecha_intento_utc TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """,
    """
    CREATE OR REPLACE VIEW vw_resumen_demanda_regional AS
    SELECT
        p.macroregion,
        p.departamento,
        p.nivel_certidumbre,
        COUNT(DISTINCT p.id_proyecto) AS total_proyectos,
        SUM(COALESCE(p.capex_obra_civil_cop, 0)) AS total_capex_cop,
        SUM(COALESCE(s.ton_total_3_anios, 0)) AS toneladas_acero_3_anios,
        SUM(COALESCE(s.ton_total_5_anios, 0)) AS toneladas_acero_5_anios
    FROM proyectos_maestro p
    LEFT JOIN secop_demanda_acero s
        ON p.id_proyecto = s.id_proyecto
    GROUP BY p.macroregion, p.departamento, p.nivel_certidumbre;
    """,
]


def init_database(db_path: Path = DEFAULT_DB_PATH, verbose: bool = True) -> Path:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(db_path)) as con:
        for stmt in DDL_STATEMENTS:
            con.execute(stmt)
        tables = con.execute("SHOW TABLES").fetchall()
    if verbose:
        print(f"[OK] Base DuckDB inicializada en: {db_path}")
        print(f"[OK] Tablas y vistas creadas ({len(tables)}): {[t[0] for t in tables]}")
    return db_path


if __name__ == "__main__":
    init_database()
