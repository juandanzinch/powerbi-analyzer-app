# Arquitectura - Power BI Project Analyzer

## 1. Objetivo

El proyecto es una Databricks App de Streamlit para analizar proyectos de
Power BI en formato `.pbip` o `.SemanticModel`. El sistema transforma TMDL y
la definicion del reporte en artefactos JSON, aplica validacion y scoring,
genera documentacion y produce visualizaciones para inspeccion interactiva.

La arquitectura tiene dos entradas:

1. `app.py`: flujo principal de la App, orientado a usuarios y cargas ZIP.
2. `main.py`: flujo CLI/local compatible con ejecuciones automatizadas.

Ambas entradas reutilizan parsers, scoring, generadores de reportes y
visualizadores. `app.py` agrega capacidades de plataforma: manejo temporal de
archivos, seguridad del ZIP, progreso, session state y descarga.

## 2. Estructura del repositorio

```text
databricks/
|-- app.py
|-- main.py
|-- app.yaml
|-- databricks.yml
|-- requirements.txt
|-- pyproject.toml
|-- parsers/
|   |-- parse_tables.py
|   |-- parse_relationships.py
|   |-- dax_lexer.py
|   |-- parse_measures.py
|   |-- parse_pages.py
|   |-- parse_report_references.py
|   |-- parse_references.py
|   |-- parse_datasources.py
|   |-- parse_power_query.py
|   |-- parse_storage.py
|   |-- parse_lineage.py
|   |-- parse_analysis.py
|   |-- parse_column_usage.py
|   |-- parse_model_structure.py
|   |-- tmdl_reader.py
|   `-- validation.py
|-- scoring/
|   |-- engine.py
|   |-- rules.yaml
|   `-- dimensions/
|       |-- base.py
|       |-- model.py
|       |-- dax.py
|       |-- report.py
|       `-- governance.py
|-- report/
|   |-- base_documentation_generator.py
|   |-- technical_documentation_generator.py
|   |-- extended_documentation_generator.py
|   `-- compliance_report_generator.py
|-- visualizers/
|   |-- relationship_graph.py
|   |-- measure_dependency.py
|   |-- complexity_heatmap.py
|   |-- schema_distribution.py
|   `-- datatype_distribution.py
`-- scripts/
    |-- ollama_client.py
    `-- ollama_generator.py
```

Los directorios `reports/`, `data/` y `graphs/` no son fuentes del
repositorio: se crean bajo un directorio temporal en la App o bajo el
directorio actual en el modo CLI.

## 3. Entrada y ciclo de vida

### 3.1 Databricks App

```text
st.file_uploader (ZIP)
        |
        v
archivo temporal upload.zip
        |
        +--> validacion de ZIP
        |      - tamano descomprimido <= 10 GB
        |      - ratio por entrada <= 200:1
        |      - extensiones bloqueadas
        |
        +--> extraccion selectiva
        |      - conserva TMDL/JSON/TMD/PBIP
        |      - conserva rutas de definicion
        |
        v
get_pbip_projects()
        |
        v
run_pipeline() por proyecto
        |
        +--> resultados en tmp/reports/<ProjectName>/
        +--> ZIP de descarga en disco
        `--> session_state["results"]
```

La entrada ZIP se escribe por bloques de 8 MB para no cargarla completa en
memoria. El ZIP de salida tambien se crea en disco. Los directorios temporales
activos se registran y se limpian al reemplazar un analisis, al fallar una
ejecucion o mediante `atexit`.

### 3.2 Descubrimiento

`find_semantic_model_dir()` localiza `definition/` en un `.SemanticModel`,
un `.pbip` extraido o una carpeta contenedora. `get_pbip_projects()` permite
procesar un proyecto directo, una carpeta con varios modelos o un ZIP con una
carpeta intermedia.

Un proyecto valido requiere al menos un `.tmdl`. El reporte es opcional y se
busca desde la raiz del proyecto para poder asociar paginas al modelo.

## 4. Pipeline interno

### 4.1 Parsers

Los parsers producen listas o diccionarios Python y, cuando reciben
`output_file`, los serializan a JSON.

| Parser | Entrada | Responsabilidad | Contrato |
| --- | --- | --- | --- |
| `parse_relationships` | TMDL | Lee relaciones, columnas, cardinalidad y estado | lista de relaciones |
| `parse_pages` | raiz PBIP | Lee paginas y visuales del reporte | lista de paginas |
| `parse_measures` | TMDL + paginas | Analiza DAX con `dax_lexer` (tokenizer + AST): dependencias, referencias a columnas con contexto (filtro, iterador, USERELATIONSHIP, TREATAS...), anti-patrones DAX001-DAX010 y huellas para duplicados | `MeasureParseResult`, `measures.json` |
| `parse_tables` | TMDL + relaciones + medidas | Lee tablas, columnas, tipos, propiedades (formato, summarizeBy, sortBy, dataCategory, isAvailableInMdx, descripciones, anotaciones), jerarquias, calculation groups y field parameters | lista de tablas |
| `parse_references` | TMDL + reporte + tablas + relaciones + medidas | Grafo consumidor -> objeto con consumidores DAX, del modelo y del reporte (`parse_report_references`); estado REPORT/INDIRECT/MODEL_ONLY/UNUSED, profundidad, ciclos, medidas puente, impacto de cambios, duplicados, revision de columnas calculadas y campos del reporte inexistentes en el modelo | `references.json`, `unused_measures.json` (actualiza `measures.json`) |
| `parse_column_usage` | tablas + relaciones + medidas + paginas + referencias | Identifica columnas utilizadas y no utilizadas | `column_usage.json` |
| `parse_model_structure` | TMDL + tablas + relaciones + uso de columnas | Analisis estructural: configuracion del modelo, auto date/time, roles RLS/OLS, jerarquias, calculation groups, field parameters, perspectivas, traducciones, cobertura de propiedades y hallazgos `ST-*` (sin perfilar datos) | `model_structure.json` |
| `parse_datasources` | TMDL | Detecta conectores M/Power Query, normaliza fuentes y sustituye parametros/expresiones compartidas para obtener endpoint y SQL nativo resueltos | `datasources.json` |
| `parse_power_query` | TMDL | Pasos por consulta, roles (cargada/staging/funcion/parametro), referencias entre consultas y hallazgos `PQ001-PQ007` (riesgos de folding, staging sin uso, consultas largas) | `power_query.json` |
| `parse_storage` | tablas + relaciones + estructura + Power Query | Modo efectivo por particion, modelo compuesto, agregaciones, actualizacion incremental y hallazgos `SM001-SM009` | `storage.json` |
| `parse_lineage` | fuentes + Power Query + storage + tablas + grafo de referencias | Grafo dirigido upstream -> downstream desde el sistema fuente hasta pagina, con confianza por enlace e impacto por objeto fuente | `lineage.json` |
| `parse_analysis` | TMDL | Clasifica tablas y determina estructura del esquema | `classifications.json` |

El orden efectivo en `run_pipeline()` es:

```text
relationships -> pages -> measures -> tables -> references
             -> column usage -> model structure -> datasources
             -> power query + storage -> lineage
             -> classifications -> scoring -> docs -> visualizations
```

Esto permite que medidas conozcan el uso en paginas y que tablas se
enriquezcan con relaciones y medidas.

### 4.2 Validacion posterior al parseo

`validate_parse_results()` no reemplaza a los parsers; verifica sus contratos
frente al material TMDL. Registra:

- `V-001`: hay TMDL, pero no se parsearon tablas;
- `V-002`: hay tablas, pero cero columnas;
- `V-003`: varias tablas sin relaciones;
- `V-004`: entrada grande sin medidas;
- `V-005`: tablas sin `column_count`;
- `V-006`: baja proporcion de archivos TMDL convertidos en tablas.

El resultado `ParseValidation` conserva confiabilidad, conteos de entrada,
issues y severidades. La UI lo presenta en Summary.

## 5. Scoring

`ScoringEngine` carga una unica fuente de reglas: `scoring/rules.yaml`.
Lee los JSON intermedios, valida estructuras, ejecuta cuatro implementaciones
de `BaseDimension` y combina los pesos:

```text
ModelHealthDimension       35%
DAXQualityDimension        25%
ReportDesignDimension     25%
GovernanceDimension        15%
```

Las dimensiones viven en `scoring/dimensions/` y devuelven issues con
severidad `CRITICAL`, `WARNING` o `INFO`, junto con penalizaciones, bonos y
desglose. `ScoringResult` agrega score global, grade, metadata y resumen de
issues. La salida persistida es `data/scoring_result.json`.

Las reglas cubren, entre otros, relaciones M:M o bidireccionales, tablas
aisladas, medidas DAX complejas, exceso de visuales por pagina, slicers sobre
hechos, RLS y convenciones de nombres.

## 6. Reportes

Los generadores implementan un patron comun mediante
`BaseDocumentationGenerator` y `DocPaths`:

- `TechnicalDocumentationGenerator`: resumen tecnico y estadisticas.
- `ExtendedDocumentationGenerator`: analisis amplio, clasificaciones,
  relaciones, medidas, columnas y visualizaciones.
- `ComplianceReportGenerator`: interpreta score, reglas e issues para generar
  el reporte de cumplimiento.

Todos escriben Markdown bajo `reports/` del proyecto. La App carga el resumen
y el analisis extendido en la pestaña Documentation, y muestra el reporte de
cumplimiento en Compliance.

## 7. Visualizadores

Los visualizadores consumen JSON ya generados y no parsean TMDL directamente:

| Modulo | Artefactos | Uso |
| --- | --- | --- |
| `relationship_graph.py` | PNG + HTML | Topologia de tablas y relaciones (sentido del filtro, riesgos) |
| `measure_dependency.py` | PNG + HTML | Red ponderada de referencias entre medidas |
| `complexity_heatmap.py` | PNG | Perfil de complejidad/performance por tabla (percentiles) |
| `schema_distribution.py` | PNG | Tablas, columnas y confianza por rol |
| `datatype_distribution.py` | PNG | Mezcla de tipos de datos del modelo y por tabla |
| `style.py` / `network_html.py` | — | Estilo comun y plantilla interactiva (vis-network) |

La importacion se protege con `VISUALIZERS_AVAILABLE`. Si una dependencia
grafica no esta instalada, la App conserva el analisis y muestra un aviso en
lugar de abortar toda la ejecucion.

## 8. Contratos de salida

```text
<output_base>/<ProjectName>/
|-- data/
|   |-- tables.json
|   |-- relationships.json
|   |-- measures.json
|   |-- pages.json
|   |-- datasources.json
|   |-- power_query.json
|   |-- storage.json
|   |-- lineage.json
|   |-- classifications.json
|   |-- column_usage.json
|   |-- references.json
|   |-- model_structure.json
|   |-- unused_measures.json
|   `-- scoring_result.json
|-- reports/
|   |-- TECHNICAL_DOCUMENTATION.md
|   |-- powerbi_analysis_<timestamp>.md
|   `-- compliance_report.md
`-- graphs/
    |-- relationship_graph.png
    |-- relationship_graph.html
    |-- measure_dependency.png
    |-- measure_dependency.html
    |-- complexity_heatmap.png
    |-- schema_distribution.png
    `-- datatype_distribution.png
```

No todos los archivos son obligatorios para todos los proyectos: paginas,
medidas, relaciones o visualizadores pueden producir resultados vacios o no
generarse si falta el insumo.

## 9. Interfaz Streamlit

`main()` configura pagina, titulo, carga y boton de analisis. Tras ejecutar
`_run_analysis()`, `_render_results()` selecciona proyecto y expone:

```text
Summary
Tables
Relationships
Measures
Visualizations
Compliance
Documentation
```

La App mantiene los resultados en `st.session_state` para permitir cambiar de
pestana y descargar sin repetir el parseo. Si se inicia un nuevo analisis, se
elimina el directorio temporal anterior.

## 10. CLI y utilidades externas

`main.py` es un orquestador local que recibe una ruta a un modelo o carpeta,
ejecuta el mismo nucleo y escribe resultados persistentes en
`Path.cwd()/reports`. No implementa la carga ZIP ni la UI.

Los scripts de Ollama son un flujo externo de enriquecimiento. Cargan los JSON
existentes y generan analisis EDA, optimizacion DAX, rendimiento y calidad
mediante un servidor local. No se importan desde `app.py` y no son necesarios
para el scoring o la documentacion base.

## 11. Configuracion y despliegue

- `app.yaml` define el comando Streamlit, puerto, direccion y limite de carga.
- `databricks.yml` define el bundle `Programación` y el target `dev`.
- `requirements.txt` contiene dependencias de runtime.
- `pyproject.toml` contiene metadata de paquete y el entry point historico
  `powerbi-analyzer = "main:main"`.

Para un entorno productivo se deben definir explicitamente targets adicionales
en `databricks.yml`, revisar el limite de carga y decidir una estrategia de
persistencia si se necesita conservar resultados entre sesiones.

## 12. Principios de diseno

1. **Separacion de responsabilidades**: parseo, validacion, scoring, reportes
   y visualizacion son modulos independientes.
2. **Contratos JSON**: los resultados intermedios desacoplan parsers de
   scoring, reportes y graficas.
3. **Fail-safe en la entrada**: el ZIP se valida y se extrae de forma
   selectiva antes de procesarse.
4. **Analisis no persistente por defecto**: la App reduce la retencion de
   datos del usuario usando directorios temporales.
5. **Degradacion controlada**: la falta de graficas no invalida los resultados
   de parseo y scoring.
6. **Reglas configurables**: umbrales de scoring viven en YAML y no en el
   codigo de cada dimension.

