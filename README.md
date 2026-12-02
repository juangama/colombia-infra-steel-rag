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

# 2. Probar extraccion inicial de contratos de obra en SECOP II
python -m src.ingestion.secop_api_client
```

## Roadmap del MVP
- **Dia 1:** Estructura del repositorio, configuraciones YAML, esquema DuckDB y conector API SECOP II.
- **Dias 2-3:** Extractor de presupuestos/APUs desestructurados (Docling + openpyxl + Pydantic) y normalizacion a toneladas.
- **Dia 4:** Indexacion vectorial filtrada de fuentes verificadas (ChromaDB) y carga de serie historica PND/ICCP.
- **Dia 5:** Agente enrutador en LangGraph (RAG documental vs. SQL deterministico).
- **Dias 6-7:** Interfaz Streamlit con mapa de demanda (Pydeck/Folium), pestana de auditoria SECOP y despliegue publico.
