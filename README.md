# Colombia Infrastructure & Steel Demand RAG (MVP)

Sistema **RAG Hibrido + Mineria de SECOP II** para analizar inversiones de infraestructura en Colombia (Convencion CCI, PND, CONPES) y proyectar la demanda real de acero (extensible a otros materiales de construccion) a 3 y 5 anos mediante extraccion estructurada de anexos de contratacion publica.

## Arquitectura de Dos Flujos

1. **Flujo A — Inteligencia Macro y Normativa (Vector DB con fuentes verificadas):**
   - Documentos oficiales (CONPES, PND, DANE) y prensa curada de la Convencion CCI con metadatos obligatorios de nivel de verificacion (`1`, `2`, `3`) y estado de auditoria (`aprobado`).
2. **Flujo B — Mineria de SECOP II y Proyeccion de Materiales (DuckDB + Extraccion Estructurada):**
   - Consulta automatizada de contratos de obra civil en `datos.gov.co` (INVIAS, IDU, ANI, Aerocivil, FFIE).
   - Extraccion de items desestructurados de presupuestos/APUs guiada por `config/materiales_config.yaml` (hoy: acero; extensible a cemento, asfalto, tuberia).

## Inicio rapido (Dia 1)

```bash
python -m venv .venv
source .venv/bin/activate  # En Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env

# 1. Inicializar base analitica DuckDB
python -m src.db.init_duckdb

# 2. Contratos de SECOP II (por NIT, paginado, con rol_en_obra)
python -m src.ingestion.secop_api_client
```

## Adquisicion de presupuestos (Dia 3)

El indice oficial de archivos de SECOP II (datos.gov.co) permite ubicar el presupuesto de cada proceso sin navegar el portal: hoy se identifica en 283 de 307 procesos de obra, el 98% del valor. La descarga automatica la bloquea SECOP (HTTP 403) desde servidores en la nube; ver opciones en [`docs/ADQUISICION_PRESUPUESTOS.md`](docs/ADQUISICION_PRESUPUESTOS.md).

```bash
python -m src.acquisition.run indexar       # indice de archivos + clasificacion (presupuesto, APU, actas...)
python -m src.acquisition.run descargar     # descarga cortes; se detiene si SECOP bloquea
python -m src.acquisition.run pendientes    # data/processed/descargas_pendientes.html para descarga manual
python -m src.acquisition.run importar      # asigna lo guardado en data/secop_inbox/ por nombre + tamano
python -m src.acquisition.run estado        # cobertura por entidad
python -m src.extraction.pipeline           # toneladas de acero desde los presupuestos
```

## Dia 2: Extractor de presupuestos

1. Descarga los anexos del contrato (presupuesto oficial, formulario de cantidades) desde SECOP II y ubicalos en:
   `data/secop_samples/<id_contrato>/` (ej. `data/secop_samples/CO1.PCCNTR.9496559/presupuesto.xlsx`).
2. Ejecuta:

```bash
python -m src.extraction.pipeline            # escribe en DuckDB + data/processed/secop_items_acero.csv
python -m src.extraction.pipeline --no-db    # solo reporte CSV
```

Que hace (`src/extraction/`):
- Lee `.xlsx/.xlsm` (openpyxl), `.xls` (xlrd) y `.pdf` (Docling, opcional).
- Detecta la fila de encabezado (incluso partida en dos filas) con los sinonimos de `config/materiales_config.yaml > extraccion`.
- Clasifica cada item en subcategorias de acero con limites de palabra y sin tildes; aplica exclusiones.
- Normaliza a toneladas solo unidades de masa. `m2`, `ml` o `un` quedan con `toneladas_normalizadas = NULL` y una alerta, sin supuestos ocultos.
- Controles de calidad que bajan `confianza_extraccion` y quedan en `alertas`: precio implicito por kg fuera de rango (detecta 'kg' vs 'ton' mal declarados), total distinto de cantidad x unitario, numeros ambiguos ('1.500'), duplicados entre hojas (RESUMEN vs PRESUPUESTO).
- **Omite las hojas de APU**: sus insumos son cantidades por unidad de otro item, y sumarlos dobla el tonelaje. La explosion de insumos (APU x cantidad) queda pendiente.
- Es idempotente: reprocesar un archivo reemplaza sus items. Cada archivo queda en `extraccion_archivos_log`.

Revision de arquitectura y riesgos: ver [`docs/ARQUITECTURA_REVISION.md`](docs/ARQUITECTURA_REVISION.md).

## Roadmap del MVP
- **Dia 1:** Estructura del repositorio, configuraciones YAML, esquema DuckDB y conector API SECOP II.
- **Dias 2-3:** Extractor de presupuestos/APUs desestructurados (Docling + openpyxl + Pydantic) y normalizacion a toneladas.
- **Dia 4:** Indexacion vectorial filtrada de fuentes verificadas (ChromaDB) y carga de serie historica PND/ICCP.
- **Dia 5:** Agente enrutador en LangGraph (RAG documental vs. SQL deterministico).
- **Dias 6-7:** Interfaz Streamlit con mapa de demanda (Pydeck/Folium), pestana de auditoria SECOP y despliegue publico.
