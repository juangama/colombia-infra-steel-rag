# Adquisición de presupuestos de SECOP II

Fecha: 2026-12-04 · Módulo: `src/acquisition/`

## 1. Qué descubrimos

**No hace falta navegar el portal de SECOP para encontrar los presupuestos.** Colombia Compra publica en datos.gov.co un índice oficial de *todos* los archivos de cada proceso, con nombre, tamaño, fecha de carga y URL de descarga directa:

| Dataset | Archivos cargados en |
|---|---|
| `3skv-9na7` | 2023 |
| `nbae-kzan` | 2024 |
| `h4m3-b4e2` | 2025 |
| `dmgg-8hin` | 2026 |

La llave de cruce es `proceso`, que en nuestra tabla de contratos se llama `referencia_proceso` (`CO1.BDOS.xxxxx`). Un mismo proceso tiene archivos repartidos en varios años: el pliego en 2025 y las adendas en 2026, por ejemplo.

### Cobertura medida (ingesta del 2026-12-04, INVIAS + IDU + ANI + Aerocivil, contratos ≥ 1.000 M COP desde 2024)

| | Procesos de obra | Con presupuesto identificado |
|---|---|---|
| Aerocivil | 100 | 100 |
| IDU | 30 | 30 |
| INVIAS | 175 | 151 (los 24 restantes, de menor cuantía, traen el presupuesto dentro de ZIP) |
| ANI | 2 | 2 |
| **Total** | **307** | **283 (92%)** |

Medido por valor, los procesos con presupuesto identificado suman el **98% de los 17,5 billones de COP**. La mayoría está en Excel (`Formulario 1 - Presupuesto Oficial.xlsx`), que es el mejor formato posible para el extractor.

Ejemplo real: para la Variante de Chachagüí (CO1.BDOS.9181916), el selector elige `Formulario 1 - Presupuesto Oficial- Adenda 3 - LP 057 2025.xlsx` (la versión vigente) de entre 156 archivos, que incluyen tres versiones anteriores del mismo formulario.

## 2. El bloqueo: la descarga automática

La URL de descarga (`community.secop.gov.co/Public/Archive/RetrieveFile/...`) responde **HTTP 403 desde un Microsoft Azure Application Gateway** a las peticiones automáticas que salen de nuestro servidor en la nube. El índice (datos.gov.co) funciona sin restricciones; solo está protegida la descarga del archivo.

**Lo que no hacemos:** simular un navegador, rotar IP, resolver captchas ni ninguna otra forma de evadir ese control. Es el control de acceso del Estado, y saltarlo pondría en riesgo legal y reputacional a un producto comercial. El descargador se identifica con su nombre, hace una pausa entre descargas y **se detiene solo** después de 3 bloqueos seguidos.

## 3. Cómo conseguimos los archivos (de más rápido a más escalable)

### Opción A: correr el descargador desde tu computador (probar primero)
No sabemos si el bloqueo es por la IP de nube o aplica a cualquier cliente automático. La prueba cuesta una línea:

```bash
python -m src.acquisition.run indexar --limite 5
python -m src.acquisition.run descargar --limite 1
```

Si descarga, el lote completo (unos 440 archivos, con pausa de 2 s) tarda alrededor de 20 minutos y no requiere nada más.

### Opción B: descarga manual asistida (funciona hoy, garantizado)
```bash
python -m src.acquisition.run pendientes   # genera data/processed/descargas_pendientes.html
```
Abres el HTML en el navegador. Está ordenado por valor del contrato y tiene un enlace directo por archivo. Guardas todo en `data/secop_inbox/` sin renombrar nada, y luego:
```bash
python -m src.acquisition.run importar     # reconoce cada archivo por nombre + tamaño exacto del índice
python -m src.extraction.pipeline          # extrae las toneladas de acero
```
El esfuerzo es acotado porque el valor está muy concentrado:

| Procesos más grandes | % del valor de obra |
|---|---|
| 10 | 46% |
| 30 | 75% |
| 50 | 85% |
| 100 | 95% |

**Con los 30 primeros (unos 45 archivos, alrededor de una hora de clics) se cubren tres cuartas partes del valor.**

### Opción C: canal institucional (escala a todo el país)
Enviar un derecho de petición (Ley 1712 de 2014, transparencia) a Colombia Compra Eficiente solicitando acceso programático o una exportación masiva de los anexos de los procesos de obra. Es lento (unos 15 días hábiles por ley), pero es la única vía legítima para cubrir entidades territoriales a escala.

## 4. Cómo se eligen los archivos (`selector.py`)

Cada archivo se clasifica por su nombre (sin tildes; `_`, `-` y `.` cuentan como espacio):

| Categoría | Ejemplos | Uso |
|---|---|---|
| `presupuesto` | Formulario 1, Presupuesto Oficial, PPTO, cantidades de obra | Principal |
| `apu` | APU, análisis de precios unitarios | Explosión de insumos (pendiente) |
| `propuesta_economica` | Propuesta/oferta económica | Respaldo si no hay presupuesto |
| `modificacion_cantidades` | Actas de mayores y menores cantidades, ítems no previstos | Cantidades realmente ejecutadas |
| `comprimido` | ZIP/RAR de proceso, pliego o anexos técnicos | Solo si no hay presupuesto suelto |
| `excluido` | CDP, registro presupuestal, cronograma, pólizas, experiencia | Nunca |

Por cada proceso: el mejor presupuesto **por lote** (Excel > PDF, adenda o definitivo > borrador, el más reciente), los APU, hasta 3 actas de modificación y los ZIP solo como último recurso. Los duplicados (mismo nombre y tamaño subidos varias veces) se colapsan.

## 5. Pendientes conocidos

- **Procesos por lotes (32):** varios contratos comparten un proceso y cada lote tiene su propio formulario. Se guardan en `data/secop_samples/_multilote/<proceso>/` y el extractor no los lee, para no sumar todos los lotes a un solo contrato. Falta asignar cada lote a su contrato, cruzando con `referencia_del_contrato` o el valor.
- **RAR/7z:** se identifican, pero no se descomprimen automáticamente (solo ZIP).
- **PDF del presupuesto:** cuando no hay Excel, se necesita Docling (y OCR si el PDF está escaneado).
- **Actas de modificación de cantidades:** se descargan, pero el extractor todavía no las interpreta como cantidades ejecutadas.
- **Entidades territoriales y FFIE:** fuera del alcance actual. FFIE no publica en SECOP II.
