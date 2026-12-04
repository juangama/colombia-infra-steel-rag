# Revision de arquitectura: colombia-infra-steel-rag

> **Estado al Dia 3 (2026-12-04):**
> - 3.1: la *ubicacion* de presupuestos esta resuelta con el indice oficial de archivos (283/307 procesos de obra, 98% del valor). La *descarga* automatica la bloquea SECOP desde la nube; hay descarga asistida y opciones documentadas en `docs/ADQUISICION_PRESUPUESTOS.md`.
> - 3.3: corregido. Filtro por NIT, paginacion y `rol_en_obra`. El universo paso de 278 a 1.250 contratos (378 de obra). FFIE confirmado fuera de SECOP II.
> - 3.5: snapshot crudo por corrida (`data/raw/secop_contratos/`) y rutas absolutas desde la raiz (los tests pasan desde cualquier carpeta).
> - Pendientes: 3.2 (geocodificacion), 3.4 (formato largo y escenarios), 3.6 (agente con herramientas cerradas).

Fecha: 2026-12-04 · Alcance: estado tras el Dia 1, el extractor del Dia 2 y el roadmap del README.

## 1. Que arquitectura tenemos hoy

Es un **monolito modular en Python, local-first y por lotes**, con dos flujos que terminan en un agente:

```
                 ┌───────────────────────── Flujo A (cualitativo) ─────────────────────────┐
 CONPES/PND/CCI ─► Markdown con front-matter ─► ChromaDB (filtro nivel_verificacion) ─┐
                                                                                       │
                 ┌───────────────────────── Flujo B (cuantitativo) ────────────────────┤
 API Socrata ────► secop_contratos_raw ─┐                                              ├─► Agente LangGraph ─► Streamlit
 Anexos SECOP ───► extractor (Dia 2) ───┼─► secop_items_materiales ─► secop_demanda_acero ─┘   (router RAG vs SQL)
 Plantillas CSV ─► proyectos_maestro / ratios / historico (carga manual) ┘
                            (todo en un archivo DuckDB)
```

Patrones que usa: ETL por lotes, una sola base analitica embebida (DuckDB), RAG con metadatos de procedencia y un agente que decide entre RAG y SQL.

## 2. Lo que esta bien decidido

- **DuckDB** es la base correcta para este volumen (miles a millones de filas, consultas analiticas, un solo usuario). No hace falta Postgres ni un data warehouse.
- **Las cifras no salen del RAG.** La idea de que los numeros vengan de SQL determinista y el texto de documentos verificados es la correcta, y es la mejor decision del diseño.
- **La gobernanza de fuentes por niveles** (N1 manda sobre N3, y si no hay respaldo el sistema se abstiene) protege contra alucinaciones en un dominio donde un numero equivocado es caro.
- **Materiales configurables por YAML.** Extender a cemento o asfalto es agregar configuracion, no codigo.

## 3. Fallas reales, ordenadas por impacto

### 3.1 Critica: el flujo B depende de documentos que el sistema no puede conseguir
La API de Socrata devuelve **metadatos** del contrato, no sus anexos. Los presupuestos y APUs estan en `community.secop.gov.co`, que es navegacion web con descargas manuales. Ademas llegan en formatos muy distintos: PDF escaneado, `.xls`, ZIP, o versiones posteriores por adenda. El roadmap da por hecho que la extraccion va a cubrir la mayoria de contratos. En la practica se van a procesar decenas, no cientos.

**Consecuencia:** el metodo *bottom-up* (APU → toneladas) no escala como metodo principal. El que de verdad va a producir el numero para la mayoria de contratos es el *top-down* (`valor del contrato × ton por mil millones COP`, tabla `ratios_parametros_acero`). Esa tabla hoy esta vacia y no tiene un plan de calibracion. **El riesgo principal del proyecto esta en esos ratios, no en el extractor.**

**Recomendacion:** invertir los roles.
- Top-down (ratios por tipologia) como metodo **principal**, aplicado al 100% de los contratos.
- Bottom-up (extractor) como mecanismo de **calibracion**: unos 20 a 40 contratos por tipologia (vias, puentes, colegios, aeropuertos, troncales) para estimar el ratio y su dispersion.
- Cada estimacion guarda su `metodo_estimacion` y un intervalo de incertidumbre.

### 3.2 Critica: la ubicacion de los contratos esta mal
En `secop_contratos_dia1.csv`, **el 100% de los 278 contratos aparece en "Distrito Capital de Bogota"**. Por ejemplo, la Variante de Chachagui en Nariño figura en Bogota. El campo `departamento` del dataset es la sede de la entidad, no el sitio de la obra. El mapa regional del Dia 6 y la vista `vw_resumen_demanda_regional` darian un resultado falso.

**Recomendacion:** geocodificar desde el texto del objeto cruzandolo con un diccionario DIVIPOLA (municipios y departamentos). Los corredores multidepartamentales se reparten con `pct_tramo_departamento`. Si no se puede ubicar, el contrato queda como "sin ubicar", nunca en Bogota por defecto.

### 3.3 Alta: el universo de contratos esta sesgado y mezclado
Datos del Dia 1:

| Hallazgo | Evidencia | Riesgo |
|---|---|---|
| Hay contratos que no son obra | Solo 174 de 278 son tipo "Obra". 58 son interventorias, mas consultorias y servicios | Si se aplica el ratio de acero a una interventoria, se cuenta dos veces la misma obra |
| FFIE no trae datos | 0 contratos (el filtro por nombre no coincide) | Colegios fuera del analisis sin que nadie lo note |
| ANI casi no aparece | 16 contratos | Las concesiones 4G/5G compran el acero de forma privada: **la demanda mas grande no esta en SECOP como items de obra** |
| Truncamiento silencioso | `limit 100` por entidad y sin paginacion | INVIAS se quedo en 99: probablemente cortado |
| Filtro por nombre (`LIKE '%INVIAS%'`) | Debe filtrarse por NIT de la entidad | Fragil e incompleto |
| Valores desactualizados | 118 contratos en estado "Modificado" | `valor_del_contrato` puede no incluir adiciones |
| Solo entidades nacionales | Faltan gobernaciones, alcaldias, Metro de Bogota, ENTerritorio, Findeter | Se pierde una parte grande de la inversion territorial |

**Recomendacion:** filtrar por NIT y paginar con `$offset`. Clasificar cada contrato con un `rol_en_obra` (obra / interventoria / consultoria / suministro) y solo aplicar ratios a la obra. Para ANI y las APP, modelar desde `proyectos_maestro` (CAPEX del CONPES o de RUAPP) y no desde SECOP. Ademas, el valor del contrato incluye gestion predial, social, ambiental y AIU; los ratios deben aplicarse a un `valor_obra_civil_neto` estimado.

### 3.4 Alta: el modelo de datos de la proyeccion no aguanta el paso del tiempo
- `secop_demanda_acero` tiene las columnas fijas `ton_2027 … ton_2031`. En 2027 hay que cambiar el esquema, y los escenarios no caben. Debe ser formato largo: `(id_registro, escenario, anio, toneladas, metodo, p10, p50, p90)`.
- **Doble conteo proyecto↔contrato**: el CAPEX de un proyecto CONPES y sus contratos SECOP describen la misma obra. Falta una tabla de enlace `contrato_proyecto` (resolucion de entidades) y una regla explicita: si hay contrato, manda el contrato; si no, el CAPEX ponderado por probabilidad.
- La vista regional suma 0 toneladas para proyectos sin contrato. Asi subestima justo lo que interesa (la demanda futura que aun no se ha contratado).
- `nivel_certidumbre` existe pero no pondera nada. Proyectar con la misma probabilidad un proyecto en estructuracion y uno en ejecucion sesga al alza. Lo historico (`pct_ejecucion_real`) deberia servir como factor de realizacion.

### 3.5 Media: falta linaje y reproducibilidad
- `INSERT OR REPLACE` sobre `secop_contratos_raw` borra la historia. Socrata cambia los registros (estados, valores), y sin snapshots no se puede auditar "que sabia el sistema el dia X".
- **Recomendacion:** capas *raw → staging → marts*. La capa raw son snapshots inmutables en Parquet por `run_id`. Las transformaciones pueden ser SQL versionado (simple, o `dbt-duckdb` si crece).
- Rutas relativas a la carpeta actual: el test del Dia 1 **falla si pytest se ejecuta fuera de la raiz** (verificado). Streamlit y los cron se rompen igual. (El codigo del Dia 2 ya resuelve las rutas desde la raiz del proyecto.)

### 3.6 Media: el agente es mas complejo de lo necesario y mas riesgoso de lo que parece
- LangGraph para un router de dos rutas es mucha maquinaria. Una llamada con *tool calling* hace lo mismo.
- El mayor riesgo es el **text-to-SQL libre** sobre el esquema: el LLM puede inventar JOINs, sumar interventorias o mezclar escenarios. Para un producto cuyo valor es el numero, conviene un **conjunto cerrado de herramientas parametrizadas** (`demanda(region, anio, escenario)`, `detalle_contrato(id)`, `buscar_documentos(query, nivel_min)`) sobre vistas ya validadas.
- `langchain-google-genai` deja el proveedor fijo. Hay que aislarlo detras de una interfaz propia.

### 3.7 Baja: la pila tecnologica y el plazo
- `docling` trae PyTorch (varios GB): hace lento el CI y complica el despliegue gratuito. En el Dia 2 lo deje como opcional.
- "Despliegue publico" con un archivo DuckDB: lo sano es construir la base en lote (GitHub Actions) y publicarla **de solo lectura** con la app.
- 7 dias es razonable para un demo, no para numeros con los que alguien vaya a tomar decisiones comerciales. Si el objetivo es usarlo con clientes (siderurgicas, distribuidores), la calibracion de ratios y la validacion contra datos de consumo aparente (Camacero, DANE) deberian tener su propia fase.

## 4. Arquitectura recomendada (ajuste, no reescritura)

```
 Ingesta (lote, idempotente, por run_id)
   ├─ Socrata por NIT + paginacion ──────────► raw/secop/<run_id>.parquet
   ├─ Anexos descargados (manual/asistido) ──► raw/anexos/<id_contrato>/
   └─ Docs verificados (front-matter) ───────► raw/docs/
 Transformacion (SQL versionado en DuckDB)
   ├─ staging: contratos limpios, rol_en_obra, geocodificacion DIVIPOLA, deflactacion ICCP
   ├─ enlace contrato↔proyecto (resolucion de entidades + revision humana)
   └─ marts: demanda_material(anio, region, material, escenario, p10/p50/p90, metodo)
 Motor de estimacion (Python determinista, testeado)
   ├─ top-down: ratios calibrados por tipologia, con dispersion
   ├─ bottom-up: extractor de APU/presupuesto → calibra ratios
   └─ probabilidad de realizacion por etapa del proyecto
 Capa de consulta
   ├─ herramientas parametrizadas sobre marts (sin SQL libre)
   ├─ RAG sobre ChromaDB solo para contexto cualitativo, con cita de fuente
   └─ LLM = orquestador de herramientas + redaccion; nunca calcula cifras
 Presentacion: Streamlit de solo lectura + pestaña de auditoria (linaje de cada tonelada)
```

## 5. Prioridades sugeridas para los proximos dias

1. Corregir la ingesta: filtro por NIT, paginacion, `rol_en_obra`, snapshots raw (medio dia).
2. Geocodificacion DIVIPOLA desde el objeto del contrato (1 dia).
3. Pasar `secop_demanda_acero` a formato largo con escenarios (medio dia).
4. Calibrar ratios: descargar a mano unos 30 presupuestos variados, pasarlos por el extractor y revisar los resultados con alertas (2 dias). **Este es el paso que le da valor real al producto.**
5. Despues de eso, el RAG y el agente con herramientas cerradas.

## 6. Limitaciones conocidas del extractor (Dia 2)

- Omite las hojas de APU. Si el acero solo aparece dentro del APU de un item compuesto (ej. "concreto reforzado"), el tonelaje del presupuesto **sale bajo**. Pendiente: explosion de insumos APU × cantidad del item padre.
- `m2` de malla, `ml` de toron y `un` no se convierten. Hace falta una tabla de pesos nominales (kg/m2 por referencia de malla, kg/m por diametro).
- La clasificacion es por palabras clave. Las descripciones abreviadas ("ACERO 60000", "HIERRO") dependen de ampliar el diccionario; una clasificacion por LLM con salida Pydantic quedaria solo como respaldo para lo no clasificado.
- Los PDF escaneados necesitan OCR. Docling lo soporta, pero no esta probado aqui.
- Si una hoja tiene varios bloques con encabezados distintos, solo se toma el primero.
- El rango de precio plausible (2.500–60.000 COP/kg) es un supuesto que falta calibrar.
