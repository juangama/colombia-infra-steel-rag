# Corpus semilla del Flujo A (RAG verificado)

Fecha de ingesta: 2026-12-04. Los 15 documentos tienen `estado_auditoria: "en_revision"`. Ninguno se
indexará hasta que un humano cambie su estado a `aprobado`. Todos pasan `validate_document()`: el
dominio coincide con el nivel declarado y el único aviso es `estado_no_aprobado`. Cada documento
está registrado en `data/templates/00_catalogo_fuentes_verificadas.csv`.

## 1. Fuentes incluidas y motivo

| doc_id | Nivel | Carpeta | Por qué se incluyó |
| :--- | :---: | :--- | :--- |
| DANE-2026-IPOC-IIIT | 1 | estadisticas_dane | Último boletín de producción de obras civiles (III trimestre de 2026, publicado el 13-nov-2026). Es la serie de actividad real por tipo de obra (vías, puentes, túneles, férreas, puertos). |
| DANE-2026-ICOCIV-OCT | 1 | estadisticas_dane | Último ICOCIV (octubre de 2026, publicado el 30-nov-2026). Es el deflactor oficial de la obra civil. Sus anexos traen la ponderación de los insumos de acero por subclase, útil para calibrar ratios. |
| DNP-2023-PND2226-PPI-TRANSPORTE | 1 | conpes_y_pnd | Cifras oficiales del PPI 2022-2026 para infraestructura de transporte (102 billones; férreo 31,3). |
| DNP-2025-CONPES4161-VIAS-PAZ | 1 | conpes_y_pnd | CONPES 4161 Vías para la Paz: 15,04 billones, 20 proyectos INVIAS, ejecución 2026-2035 (programa visto en los contratos del INVIAS de 2026). |
| DNP-2026-CONPES4205-AEROPUERTOS | 1 | conpes_y_pnd | CONPES 4205: 6,54 billones para 25 aeropuertos y aeródromos, 2026-2035. |
| DNP-2026-CONPES-FERROVIARIO | 1 | conpes_y_pnd | Política ferroviaria (borrador), CONPES 4160 (1,5 billones), CONPES 4190 Regiotram del Norte (17,3 billones) y APP La Dorada – Chiriguaná. |
| DNP-2026-BASES-PND-2026-2030 | 1 | conpes_y_pnd | Bases del PND 2026-2030, que regirá 2027-2030. Portafolio de 2.495 proyectos por 566,9 billones (valor reportado). |
| DNP-2026-CCI23-PMTI-PPI | 1 | convencion_cci | Anuncio oficial en el Congreso de la CCI: PMTI 2027-2057 (288 billones por modo) y PPI 2027-2030 (2.839 billones; 44,7% privado). |
| ANI-2026-CCI23-HOJA-RUTA-2030 | 1 | convencion_cci | Hoja de ruta de la ANI a 2030: brecha presupuestal de 2027 (más de 31 frente a ~10,8 billones) y avance 4G/5G. |
| INVIAS-2026-CCI23-INVERSION-699 | 1 | convencion_cci | Hoja de ruta del INVIAS para el cuatrienio: 69,9 billones; 6,4 billones en 27 corredores; CONPES de 25 billones en 2027. |
| CCI-2026-INFRA-A-FONDO-4 | 2 | informes_sectoriales | Ejecución real del sector transporte en 2025 (46,3%) y obras INVIAS rezagadas. Insumo para el factor de ejecución. |
| ANDI-CCPA-2026-ACERO-LARGOS | 2 | informes_sectoriales | Consumo aparente de aceros largos 2020-2025, producción 2025 y comparación ene-oct 2024-2025 por producto. Sustituye a Camacero, que no publica cifras. |
| PRENSA-PF-2026-CCI23-72PROYECTOS | 3 | prensa | Apertura del XXIII Congreso: diagnóstico de la CCI (inversión en transporte ~1% del PIB; 72 proyectos). |
| PRENSA-PF-2026-CCI23-CIERRE | 3 | prensa | Cierre del Congreso: anuncios presidenciales y cinco compromisos Gobierno-CCI (Canal del Dique, puertos, Chocó). |
| PRENSA-PF-2026-PGN2027 | 3 | prensa | PGN 2027 aprobado; sector Transporte con 21,67 billones. Es provisional hasta obtener la fuente de MinHacienda. |

Todos los documentos se leyeron completos desde la URL oficial. Los PDF se extrajeron con
`pdftotext`; las láminas en imagen de la ANDI se transcribieron visualmente y están marcadas para
revisión manual.

## 2. Fuentes buscadas y no verificadas

| Fuente buscada | URL intentada | Motivo |
| :--- | :--- | :--- |
| PPI 2023-2026 (documento oficial del PND) | https://colaboracion.dnp.gov.co/CDT/portalDNP/PND-2023/2023-05-04-plan-plurianual-de-inversiones-2023-2026.pdf | colaboracion.dnp.gov.co no envía el certificado intermedio (GlobalSign RSA OV SSL CA 2018). La verificación TLS falla y no se desactivó. |
| Ley 2294 de 2023 | https://colaboracion.dnp.gov.co/CDT/portalDNP/PND-2023/Ley_2294_del_19_de_mayo_de_2023.pdf | Mismo motivo (TLS). |
| CONPES 4160 (PDF) | https://colaboracion.dnp.gov.co/CDT/Conpes/Econ%C3%B3micos/4160.pdf | Mismo motivo (TLS). |
| CONPES 4161, 4190 y 4205 (PDF) | Repositorio colaboracion.dnp.gov.co/CDT/Conpes/ | Mismo motivo. Solo se leyeron los comunicados del DNP. |
| Bases del PND 2026-2030 (PDF) | https://colaboracion.dnp.gov.co/CDT/Prensa/Publicaciones/bases-pnd-2026-2030-2026-11-13.pdf | Mismo motivo (TLS). |
| Seguimiento sectorial de inversión en transporte (I trimestre de 2026) | https://colaboracion.dnp.gov.co/CDT/Inversiones%20y%20finanzas%20pblicas/Informes%20de%20Seguimiento%20Sectorial/2026%20I/informe_I_trimestre_2026_Transporte.pdf | Mismo motivo (TLS). |
| Marco Fiscal de Mediano Plazo 2026 | https://www.minhacienda.gov.co/pol%C3%ADtica-fiscal/marco-fiscal-de-mediano-plazo/2026 | minhacienda.gov.co responde con un desafío anti-bots (redirección 303 en bucle). No se intentó evadirlo. |
| Comunicados del PGN 2027 (radicación y aprobación) | https://www.minhacienda.gov.co/w/pgn-2027-mantiene-monto-634-billones y https://www.minhacienda.gov.co/documents/20119/2969910/Comunicado+-+PGN+2027+aprobado.pdf/... | Mismo motivo (anti-bots). |
| Aval fiscal del CONFIS, Tren de Zipaquirá (Documento DGPPN No. 92) | https://www.minhacienda.gov.co/documents/d/portal/documento-dgppn-no-92-tren-de-zipaquira-vf-excepcionales?download=true | Mismo motivo (anti-bots). |
| Conclusiones oficiales del XXIII Congreso de la CCI ("Compromisos de Cartagena") | https://congreso.infraestructura.org.co/ y /media-center; https://infraestructura.org.co/noticias-ccinformativo | Se revisaron ambos sitios. No hay un documento oficial publicado con los compromisos ni con la lista de los 72 proyectos; solo enlaces a prensa. |
| Informe completo "Infraestructura A Fondo" edición 4 | https://infraafondo.com/infraestructura-fondo-edicion-4 | Dominio no incluido en fuentes_permitidas.yaml. No se consultó. |
| Estadísticas de Camacero | https://www.camacero.org/ y https://www.camacero.org/entradas.html | El sitio no publica cifras ("No encontramos noticias") y enlaza a infoacero.co, fuera de la lista permitida. Se usó en su lugar la Cámara de Productores de Acero de la ANDI (nivel 2). |
| Boletín IIOC (Indicador de Inversión en Obras Civiles) | (búsqueda) | La operación ya no aparece entre los boletines vigentes. El IPOC es la serie activa. No se verificó en una fuente DANE la fecha de descontinuación del IIOC. |
| Índice de costos de construcción pesada (ICCP) | (búsqueda) | Los boletines vigentes del DANE corresponden al ICOCIV, que es el que se ingirió. No se encontró un "ICCP" vigente. |

Restricciones del entorno: el entorno de red solo permitía datos.gov.co y SECOP. Se ampliaron, con
aprobación, los hosts de nivel 1 a 3 del YAML más www.andi.com.co, andi.com.co y
congreso.infraestructura.org.co. dnp.gov.co sin "www" sigue bloqueado; se usó www.dnp.gov.co.

## 3. Huecos de información para proyectar acero 2027-2031

1. **Cronogramas anuales de vigencias futuras** de los CONPES 4161, 4160, 4190 y 4205, y de las
   concesiones 5G. Los comunicados dan totales y periodos (2026-2035), no el perfil año a año. Es
   el hueco más crítico para la curva S.
2. **PPI 2027-2030 por sector**: solo se conoce el total (2.839 billones) y la participación
   privada. Falta la línea "transporte" y su división pública y privada.
3. **Lista y montos de los 64 proyectos del PMTI 2027-2057** y de los ~60 proyectos del CONPES
   "Vías de la Patria Milagro" (25 billones, previsto para 2027).
4. **PGN 2027 oficial por entidad** (ANI, INVIAS, Aerocivil), separado en funcionamiento e
   inversión. Hoy solo hay prensa (21,67 billones del sector) y la cifra "cercana a 10,8 billones"
   de la ANI.
5. **MFMP 2026**: senda de inversión pública y de vigencias futuras 2027-2031 y supuestos de PIB
   para convertir "% del PIB" a COP.
6. **Consumo de acero por sector usuario** (infraestructura frente a edificación) y **aceros
   planos y estructurales**: la ANDI solo publica aceros largos agregados. Sin esto no hay ancla de
   mercado para la participación de la infraestructura.
7. **Ratios físicos de acero por tipología** (t/km de vía, t/m² de puente, t/km de férrea). El
   ICOCIV da participaciones en el costo, no toneladas. Se necesitan presupuestos de obra o APU
   (SECOP II, APU regionalizados del INVIAS).
8. **Factor de ejecución histórico** por entidad (apropiación, compromiso y pago) desde el PTE de
   MinHacienda. Solo se tiene el 46,3% de 2025 según la CCI (nivel 2).
9. **Ejecución del IPOC del IV trimestre de 2025** y serie completa para calibrar la relación entre
   inversión presupuestada y producción.
10. **Lista de los 72 proyectos de la CCI y "Compromisos de Cartagena"** en documento oficial.

## 4. Documentos que el usuario debe conseguir a mano (prioridad)

1. **PDF de los CONPES 4161, 4160, 4190 y 4205** y del borrador del CONPES de modernización
   ferroviaria. Descargarlos desde un navegador en colaboracion.dnp.gov.co/CDT/Conpes, que acepta el
   certificado. Guardarlos con un `.meta.yaml` (nivel 1).
2. **Bases del PND 2026-2030** (colaboracion.dnp.gov.co/CDT/Prensa/Publicaciones/bases-pnd-2026-2030-2026-11-13.pdf),
   en especial el capítulo de infraestructura y el PPI 2027-2030.
3. **Marco Fiscal de Mediano Plazo 2026** (minhacienda.gov.co): tablas de inversión y vigencias
   futuras aprobadas por sector.
4. **Decreto de liquidación del PGN 2027** y anexo de inversión por entidad (MinHacienda / Diario
   Oficial), para reemplazar PRENSA-PF-2026-PGN2027.
5. **Informe de seguimiento sectorial de transporte** del DNP (I-III trimestre de 2026) y la
   ejecución del PTE por entidad 2019-2026.
6. **Relatoría y "Compromisos de Cartagena" del XXIII Congreso**, solicitados directamente a la CCI,
   además del informe completo "Infraestructura A Fondo" (edición 4 o la más reciente).
7. **Consumo aparente por producto y sector usuario** (incluidos planos, perfiles y tubería),
   solicitado a la Cámara Colombiana de Productores de Acero (ANDI) y a Camacero, además del archivo
   Google Sheets enlazado por la ANDI (no se abrió por estar fuera de los dominios permitidos).
8. **Ficha metodológica del ICOCIV** (definición de los insumos "Acero" y "Acero corrugado") y el
   boletín IPOC del IV trimestre de 2025.

## 5. Siguientes pasos sugeridos

- Revisión humana de cada documento (sobre todo las cifras transcritas de imágenes en
  ANDI-CCPA-2026-ACERO-LARGOS) y cambio de `estado_auditoria` a `aprobado` uno por uno.
- Cuando estén los PDF de nivel 1 (CONPES, MFMP, PGN), marcar las cifras de prensa de nivel 3 como
  sustituidas.
