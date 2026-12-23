# Power BI Documentation Generator

Aplicacion para documentar automaticamente modelos semanticos de Power BI en
formato `.pbip` y `.SemanticModel`. Analiza las definiciones TMDL y entrega una
vista previa detallada del modelo (origen de datos, tablas, relaciones, medidas,
uso, estructura y cumplimiento) junto con documentacion descargable (Markdown y
ZIP con gráficos).

El analisis es temporal. Los archivos se escriben en un directorio temporal, no
se persisten en un lakehouse ni en una base de datos, y se eliminan al iniciar un
nuevo analisis o al terminar la sesion.

## Capacidades

- Lectura de modelos semanticos TMDL desde `.SemanticModel/definition/`.
- Vista previa en una sola pagina con: resumen y puntuacion, origen de los datos
  (parametros, Power Query y almacenamiento), tablas, relaciones, medidas, uso y
  dependencias, estructura del modelo, cumplimiento y documentacion.
- Validacion posterior al parseo para detectar resultados incompletos antes de
  confiar en el score.
- Scoring del modelo en cuatro dimensiones: modelo, DAX, diseno del reporte y
  gobernanza.
- Documentacion: resumen ejecutivo en Markdown; documentacion tecnica y extendida
  en un ZIP con sus gráficos, con bloque de texto para copiar (por ejemplo, a
  Confluence).
- Procesamiento de archivos grandes mediante escritura por bloques y extraccion
  selectiva de los archivos relevantes.

## Arquitectura de ejecucion

```text
Usuario
  |
  v
Streamlit (app.py)
  |  carga ZIP a disco temporal
  |  valida seguridad del ZIP
  |  extrae solo archivos de analisis
  v
Descubrimiento de proyectos
  |
  v
Pipeline por proyecto (pipeline.py)
  |-- parsers/
  |-- parsers/validation.py
  |-- scoring/
  `-- report/
  |
  v
Vista previa en la App + documentos Markdown descargables
```

## Inicio rapido local

### Requisitos

- Python 3.10 o superior recomendado. El codigo usa anotaciones y tipos
  modernos; `pyproject.toml` contiene metadata historica de Python 3.6.
- Dependencias declaradas en `requirements.txt`.
- Un proyecto Power BI exportado como ZIP.

### Instalacion

```bash
python -m venv .venv

# Windows
.venv\Scripts\activate

pip install -r requirements.txt
```

### Ejecutar la App

```bash
streamlit run app.py --server.port 8000 --server.address 0.0.0.0
```

Tambien se puede usar la configuracion de `app.yaml`, que ejecuta:

```text
streamlit run app.py --server.port 8000 --server.address 0.0.0.0
```

con un limite de carga de 4000 MB y proteccion XSRF desactivada para el
entorno de la App.

## Despliegue en Databricks

El proyecto incluye un Declarative Automation Bundle en `databricks.yml`.
El target configurado actualmente es `dev`; los targets de staging o
produccion deben agregarse antes de usarlos.

Flujo general:

1. Abrir la carpeta en VS Code con la extension de Databricks.
2. Configurar el workspace y el target del bundle.
3. Validar y desplegar el bundle desde la extension o con la CLI de Databricks.
4. Abrir la App y cargar el ZIP desde la interfaz.

Los archivos `.databricks/` contienen configuracion local del entorno y
snapshots de sincronizacion; no forman parte del pipeline de analisis.

## Formato de entrada

El ZIP debe contener, como minimo, una carpeta con la definicion del modelo:

```text
MyProject.zip
`-- MyProject/
    |-- MyProject.SemanticModel/
    |   `-- definition/
    |       |-- model.tmdl
    |       |-- relationships.tmdl
    |       |-- expressions.tmdl
    |       `-- tables/
    |           |-- Sales.tmdl
    |           `-- Products.tmdl
    `-- MyProject.Report/              (opcional)
        `-- definition/
            `-- pages/
```

El reporte es opcional. Cuando existe, `parse_pages.py` obtiene las paginas y
sus visuales; esa informacion alimenta el scoring de diseno y la documentacion.
La App tambien acepta un ZIP con varios `.SemanticModel`, procesandolos de
forma independiente.

## Seguridad y manejo de archivos

Antes de extraer el ZIP, `app.py`:

- rechaza archivos que no sean ZIP validos;
- limita el tamano descomprimido acumulado a 10 GB;
- rechaza ratios de compresion sospechosos por entrada;
- bloquea archivos ejecutables, scripts y archivos comprimidos anidados;
- extrae solo extensiones y rutas necesarias (`.tmdl`, `.json`, `.tmd`, `.pbip`
  y carpetas de definicion);
- elimina el ZIP original despues de la extraccion selectiva.

El limite de carga de Streamlit esta definido en `app.yaml` como 4000 MB.

## Pipeline de analisis

### 1. Parseo

Los parsers leen los TMDL y el reporte para producir contratos JSON:

| Modulo | Responsabilidad | Salida |
| --- | --- | --- |
| `parse_relationships.py` | Relaciones, cardinalidad, actividad y filtros | `relationships.json` |
| `parse_pages.py` | Paginas y visuales del reporte | `pages.json` |
| `parse_measures.py` | Medidas DAX (analizadas con `dax_lexer.py`): complejidad, dependencias, referencias a columnas con su contexto y anti-patrones | `measures.json` |
| `parse_tables.py` | Tablas, columnas, tipos y metadatos | `tables.json` |
| `parse_references.py` | Grafo de referencias de columnas y medidas: consumidores DAX, del modelo (relaciones, sortBy, jerarquias, RLS, field parameters, calculation items) y del reporte; estado de uso, profundidad, ciclos, impacto de cambios, duplicados y anti-patrones | `references.json`, `unused_measures.json` |
| `parse_column_usage.py` | Uso y columnas no utilizadas (a partir de `references.json`) | `column_usage.json` |
| `parse_model_structure.py` | Estructura del modelo: configuracion, auto date/time, roles RLS/OLS, jerarquias, calculation groups, field parameters, perspectivas, traducciones, cobertura de propiedades y hallazgos estructurales | `model_structure.json` |
| `parse_datasources.py` | Conectores y fuentes M/Power Query; sustituye parametros y expresiones compartidas (`expressions.tmdl`) para obtener el endpoint y el SQL nativo reales | `datasources.json` |
| `parse_power_query.py` | Analisis de Power Query: pasos por consulta, rol (cargada, staging, funcion, parametro), referencias entre consultas y pasos que rompen el query folding (`Table.Buffer`, `Table.AddColumn` con funciones, merges entre fuentes, `Value.NativeQuery` sin `EnableFolding=true`) | `power_query.json` |
| `parse_storage.py` | Modo de almacenamiento por particion (Import, DirectQuery, Dual, Direct Lake), modelo compuesto, agregaciones y actualizacion incremental (`refreshPolicy`, `RangeStart`/`RangeEnd`) | `storage.json` |
| `parse_lineage.py` | Linaje completo: sistema fuente > objeto fuente > consulta > tabla > columna > medida > visual > pagina, con confianza `declared`/`parsed`/`inferred` por enlace | `lineage.json` |
| `parse_analysis.py` | Clasificacion de tablas y forma del esquema | `classifications.json` |

El orden es intencional: relaciones y medidas se calculan antes de tablas para
que los parsers posteriores puedan enriquecer sus resultados.

`tmdl_reader.py` convierte cada archivo TMDL en un arbol de objetos
(propiedades, flags, expresiones, anotaciones y descripciones `///`) que usan
`parse_tables.py` y `parse_model_structure.py`.

`dax_lexer.py` tokeniza y analiza DAX (comentarios, cadenas con `[`, comillas
escapadas, `VAR`, medidas y columnas con el mismo nombre) sin expresiones
regulares. `parse_report_references.py` recorre visuales, filtros de
visual/pagina/reporte, paginas tooltip y drillthrough, bookmarks, formato
condicional y layouts moviles. Estados de uso: `REPORT` (uso directo en el
reporte), `INDIRECT` (llega al reporte a traves de otras medidas/columnas),
`MODEL_ONLY` (solo dentro del modelo) y `UNUSED`. Otros reportes conectados al
mismo modelo no son visibles.

> El analisis es **estructural**: se basa solo en las definiciones TMDL. No se
> cargan ni perfilan datos, por lo que no se reportan cardinalidades ni memoria
> reales. Las heuristicas de columnas (claves de texto, fechas con hora,
> decimales con formato entero, columnas no referenciadas...) son senales de
> definicion que conviene revisar.

### 2. Validacion

`parsers/validation.py` compara el contenido TMDL con los resultados parseados.
Detecta, entre otros casos, cero tablas con TMDL presente, tablas sin columnas,
modelos con varias tablas sin relaciones, ausencia sospechosa de medidas y
ratios bajos de archivos parseados. Una validacion no confiable se muestra en
la interfaz y debe revisarse antes de interpretar el score.

### 3. Scoring

`scoring/engine.py` carga `scoring/rules.yaml` y combina cuatro dimensiones:

- **Model health (35%)**: relaciones, tablas aisladas, cardinalidad,
  clasificacion y claves.
- **DAX quality (25%)**: complejidad, `VAR`, iteradores, formato y duplicacion.
- **Report design (25%)**: densidad de visuales, slicers, visuales ocultos y
  navegacion.
- **Governance (15%)**: RLS, convenciones de nombres y documentacion.

El resultado incluye score global de 0 a 100, grade, score por dimension,
issues, penalizaciones, bonos y metadata de auditoria.

### 4. Documentacion

Los generadores de `report/` crean:

- `TECHNICAL_DOCUMENTATION.md`: documentacion tecnica del modelo.
- `powerbi_analysis_<timestamp>.md`: documentacion extendida con detalle del modelo.
- `compliance_report.md`: score, severidades e issues por dimension.
- `graphs/`: gráficos generados por `visualizers/` (PNG y HTML interactivo de los
  grafos de relaciones y de referencias de medidas). La documentación técnica y la
  extendida los incluyen en la sección *Visualizations*.

El resumen ejecutivo se genera en Markdown desde `insights/executive_report.py`
(`build_markdown`): puntuacion, veredicto, estado por area e indicadores clave.
No contiene acciones ni priorizaciones.

## Resultados descargables

Los documentos se descargan desde la vista previa. El resumen ejecutivo y el
reporte de cumplimiento se descargan en Markdown. La documentacion tecnica y la
extendida se descargan en un ZIP con las carpetas `reports/` y `graphs/`, para que
los enlaces a los gráficos funcionen. Tambien se puede copiar el texto con el
bloque de codigo de la vista previa.

La CLI escribe el mismo contenido en disco:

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
|-- graphs/                 (PNG y HTML interactivo de los gráficos)
`-- reports/
    |-- compliance_report.md
    |-- TECHNICAL_DOCUMENTATION.md
    `-- powerbi_analysis_<timestamp>.md
```

Algunos archivos pueden no generarse si el proyecto no contiene el insumo
correspondiente.

## Vista previa de la App

`app.py` muestra todo el analisis en una sola pagina, en este orden:

- **Resumen**: puntuacion, grado, conteo de issues por severidad, puntuacion por
  dimension e indicadores clave.
- **Origen de los datos**: parametros, objetos de origen y su impacto en el
  informe, Power Query y almacenamiento.
- **Tablas**: clasificacion, columnas y tablas con su origen.
- **Relaciones**: cardinalidad, direccion de filtro, actividad y filtros.
- **Medidas**: expresiones, complejidad, dependencias y tabla propietaria.
- **Uso y dependencias**: estado de uso de columnas y medidas y explorador de objetos.
- **Estructura del modelo**: configuracion, roles RLS/OLS, jerarquias, calculation
  groups, perspectivas, traducciones y hallazgos estructurales.
- **Cumplimiento**: reporte de cumplimiento con descarga en Markdown.
- **Documentación**: resumen ejecutivo, documentación técnica y extendida. La
  técnica y la extendida se descargan en ZIP con sus gráficos. Debajo se muestran
  los gráficos (PNG, y HTML interactivo en un desplegable).

## Modo CLI

`main.py` ejecuta el mismo pipeline sin interfaz web:

```bash
python main.py path\to\MyProject.SemanticModel
python main.py path\to\folder\with\projects
```

Escribe `data/<ProjectName>/` y `reports/<ProjectName>/` en el directorio actual.

## Dependencias principales

Las versiones y la lista completa estan en `requirements.txt`:

- Streamlit para la App.
- networkx para el analisis de referencias y linaje.
- plotly para los gráficos interactivos y pyvis para los grafos (`visualizers/`).
- PyYAML para las reglas de scoring.
- databricks-sdk para el enriquecimiento con IA (clasificacion de tablas con
  Foundation Model en Databricks, `enrichment/llm_classifier.py`).


## Estructura del repositorio

```text
./
|-- app.py                  # Vista previa Streamlit y descargas
|-- main.py                 # Entrada CLI
|-- pipeline.py             # Pipeline compartido por la App y la CLI
|-- app.yaml                # Comando y parametros de Streamlit
|-- databricks.yml          # Declarative Automation Bundle
|-- requirements.txt
|-- pyproject.toml
|-- parsers/                # TMDL, reporte, fuentes y validacion
|-- scoring/                # Motor, dimensiones y reglas YAML
|-- insights/               # Indicadores y resumen ejecutivo (Markdown)
|-- visualizers/            # Gráficos PNG y HTML para la documentación
|-- report/                 # Generadores Markdown
`-- enrichment/             # Clasificacion de tablas con IA (opcional)
```

## Solucion de problemas

- **No se encuentra un proyecto**: verifica que exista
  `.SemanticModel/definition/` con archivos `.tmdl`.
- **La carga es rechazada**: revisa que el ZIP no incluya ejecutables,
  scripts, archivos comprimidos anidados ni una compresion anomala.
- **No hay paginas**: el `MyProject.Report/definition/` es opcional, pero debe
  conservarse dentro del ZIP para analizar el diseno del reporte.
- **El score no aparece**: valida que `scoring/rules.yaml` este presente y que
  se hayan generado los JSON de entrada.
- **La vista previa no muestra una seccion**: revisa la advertencia de
  validacion y los errores de documentacion en la pagina; un fallo de scoring o
  de un generador no detiene el analisis.

