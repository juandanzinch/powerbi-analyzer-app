# Power BI Project Analyzer — Referencia de la vista previa

Documentación de cada sección de la vista previa que genera la aplicación
al analizar un proyecto Power BI (`.pbip` / `.SemanticModel`). Se describe qué
muestra, de dónde viene la información, qué significa cada campo y cómo
interpretar los resultados.

> **Nota sobre el alcance del análisis.** Todo el análisis es *estructural*:
se basa exclusivamente en las definiciones TMDL y en los archivos de reporte
(PBIR). No se cargan ni perfilan datos reales, por lo que no se reportan
cardinalidades, tamaños en memoria ni latencias de consulta. Las heurísticas
son señales de definición que convienen revisar.

---

## Índice

1. [Resumen](#1-resumen)
2. [Origen de los datos](#2-origen-de-los-datos)
3. [Tablas](#3-tablas)
4. [Relaciones](#4-relaciones)
5. [Medidas](#5-medidas)
6. [Uso y dependencias](#6-uso-y-dependencias)
7. [Estructura del modelo](#7-estructura-del-modelo)
8. [Cumplimiento](#8-cumplimiento)
9. [Documentación](#9-documentación)

---

## 1. Resumen

**Propósito:** visión ejecutiva del estado de salud del modelo semántico.
Es la primera sección de la vista previa.

### 1.1 Puntuación y nota global

| Elemento | Descripción |
| --- | --- |
| **Nota** | Calificación de A a F derivada de la puntuación global (0–100). |
| **Puntuación** | Promedio ponderado de las cuatro dimensiones de scoring (ver sección [Cumplimiento](#8-cumplimiento)). |

Escala de notas:

| Rango | Nota |
| --- | --- |
| 90–100 | A |
| 80–89 | B |
| 70–79 | C |
| 60–69 | D |
| 0–59 | F |

### 1.2 Métricas principales

Cuatro KPIs en línea:

| KPI | Fuente | Qué mide |
| --- | --- | --- |
| **Tablas** | `tables.json` | Cantidad total de tablas del modelo semántico (incluye tablas auto date/time). |
| **Relaciones** | `relationships.json` | Relaciones definidas entre tablas. |
| **Medidas** | `measures.json` | Medidas DAX del modelo. |
| **Páginas** | `pages.json` | Páginas del reporte (solo si el proyecto incluye la carpeta `*.Report/`). |

### 1.3 Dimensiones y conteo de issues

Una tarjeta por dimensión de scoring, con su semáforo y su puntuación
(ver [Cumplimiento](#8-cumplimiento)). Además, tres métricas (visibles solo
si el scoring fue exitoso):

| Métrica | Significado |
| --- | --- |
| **Críticos** | Problemas severos que bloquean deployment o afectan la confiabilidad (ej. sin relaciones con varias tablas, FILTER sobre tabla completa). |
| **Avisos** | Problemas que deben resolverse antes del siguiente sprint (ej. tablas aisladas, medidas sin formato). |
| **Informativos** | Mejoras recomendadas de bajo impacto inmediato (ej. sugerencias de naming). |

### 1.4 Indicadores clave

Porcentajes de calidad del modelo. Cada indicador muestra cuántos elementos
cumplen sobre el total y un semáforo: verde (≥ 80 %), ámbar (50–79 %) o
rojo (< 50 %). Solo aparecen los indicadores que tienen datos.

| Indicador | Qué mide |
| --- | --- |
| **Columnas en uso** | Columnas (sin auto date/time) usadas por un visual, una medida, una relación u otra parte del modelo. |
| **Medidas en uso** | Medidas que aparecen en el informe o que usan otras medidas. |
| **Medidas con formato de número** | Medidas con formato definido (%, moneda, decimales). |
| **Medidas con descripción** | Medidas con descripción, que aparece como ayuda en la lista de campos. |
| **Tablas conectadas al modelo** | Tablas de datos con al menos una relación. Solo si hay más de una tabla. |
| **Tablas con origen identificado** | Tablas para las que se sabe de qué sistema y objeto vienen los datos. |
| **Campos del informe que funcionan** | Campos de visuales, filtros y marcadores que apuntan a algo que existe en el modelo. Solo si hay páginas. |

### 1.5 Clasificación de tablas con IA

Si la clasificación con IA está activa, se indica cuántas tablas dudosas se
han clasificado con IA y con qué modelo. Si no, se indica que todas las
tablas se han clasificado por reglas con confianza suficiente.

### 1.6 Avisos de lectura de los archivos

Desplegable que aparece cuando `parsers/validation.py` detecta anomalías
entre el material TMDL y los resultados parseados. Si la validación no es
fiable, se muestra un aviso de error indicando que la puntuación puede no
ser precisa.

Códigos de validación:

| Código | Severidad | Descripción |
| --- | --- | --- |
| V-001 | CRITICAL | Hay archivos TMDL pero no se parsearon tablas. |
| V-002 | CRITICAL | Se parsearon tablas pero cero columnas. |
| V-003 | WARNING | Varias tablas sin relaciones (posible parseo incompleto). |
| V-004 | WARNING | Entrada grande sin medidas detectadas. |
| V-005 | WARNING | Tablas sin conteo de columnas (`column_count` ausente). |
| V-006 | WARNING | Baja proporción de archivos TMDL convertidos en tablas. |

---

## 2. Origen de los datos

**Propósito:** de dónde vienen los datos del modelo: sistemas y objetos de
origen, consultas de Power Query, parámetros, modos de almacenamiento e
impacto de cada origen en el informe.

Fuentes: `lineage`, `power_query` y `storage` (generados por los parsers de
linaje, Power Query y almacenamiento).

El análisis es *estructural*: el linaje se deduce del código M, de las
particiones, del DAX y de los archivos del informe. No se conecta a los
orígenes. Cada enlace tiene una confianza: **declarada** (archivos del modelo
e informe), **analizada** (texto M o SQL) o **inferida** (coincidencia de
nombres de columna).

### 2.1 Resumen de linaje

| KPI | Descripción |
| --- | --- |
| **Sistemas de origen** | Sistemas de origen distintos detectados. |
| **Objetos de origen** | Tablas, vistas o archivos de origen. El tooltip indica cuántos llegan a un visual, página o marcador. |
| **Tablas con origen** | Tablas con origen identificado sobre el total de tablas. |
| **Columnas enlazadas a una columna de origen** | Solo fuentes de base de datos. Coincidencia por nombre de columna (inferida). |

### 2.2 Parámetros de Power Query

Tabla con nombre, tipo, valor actual y las consultas que lo usan.

### 2.3 Objetos de origen y su impacto en el informe

Una fila por objeto de origen: sistema, tipo, consultas, tablas, medidas,
visuales, páginas y si llega al informe.

### 2.4 Tablas y su origen

Una fila por tabla: modo de almacenamiento, objetos de origen, consultas,
parámetros, tablas de las que se alimenta en DAX, visuales y páginas.

Desplegable **Limitaciones del linaje** con las limitaciones del análisis.

### 2.5 Power Query (desplegable)

- **Métricas:** consultas, pasos aplicados, consultas con *query folding* y
  consultas con riesgos de folding.
- **Hallazgos:** código, severidad, consulta, paso, detalle y cómo corregirlo.
- **Consultas:** rol, grupo, fuentes, número de pasos y referencias.
- **Pasos aplicados:** al elegir una consulta, sus pasos en orden y las
  columnas renombradas, añadidas o expandidas.

### 2.6 Modos de almacenamiento (desplegable)

- **Métricas:** modo por defecto, si es un modelo compuesto, tablas de
  agregación y tablas con actualización incremental.
- **Hallazgos:** código, severidad, tabla, detalle y cómo corregirlo.
- **Tablas:** modo de almacenamiento, particiones, fuentes, agregación y
  actualización incremental de cada tabla.

---

## 3. Tablas

**Propósito:** inventario completo de tablas del modelo semántico con su
clasificación, composición y estado de uso.

### 3.1 Tabla principal

| Columna | Fuente | Descripción |
| --- | --- | --- |
| **Table** | `tables.json` | Nombre de la tabla tal como está definida en el TMDL. |
| **Role (inferred)** | `classifications.json` | Clasificación heurística del rol de la tabla en el esquema. Valores posibles: `FACT`, `DIMENSION`, `BRIDGE`, `CALCULATION`, `PARAMETER`, `AUTO_DATE`, `OTHER`. La clasificación se basa en nombre, columnas, relaciones y fan-in/fan-out. |
| **Confidence** | `classifications.json` | Grado de certeza de la clasificación (0–100%). Un valor < 60% indica ambigüedad y penaliza en scoring. |
| **Definition** | `tables.json` → `table_kind` | Cómo está declarada la tabla en TMDL. Etiquetas: Source query (M), Calculated table (DAX), Measure table, Calculation group, Field parameter, What-if parameter, Auto date/time table, Unknown. |
| **Columns** | `tables.json` → `column_count` | Número total de columnas de la tabla. |
| **Calculated columns** | `tables.json` → `calculated_column_count` | Columnas calculadas (DAX, evaluadas en refresh). |
| **Hidden columns** | `tables.json` → `hidden_column_count` | Columnas marcadas como ocultas (`isHidden`). |
| **Columns used in report** | `references.json` → columnas con status `REPORT` o `INDIRECT` | Columnas que llegan al reporte (directamente o a través de medidas). |
| **Columns model-only** | `references.json` → status `MODEL_ONLY` | Columnas usadas solo dentro del modelo (relaciones, sortBy, jerarquías, RLS) pero que no aparecen en el reporte. |
| **Columns unused** | `references.json` → status `UNUSED` | Columnas que no tienen ningún consumidor detectado (ni en DAX, ni en el modelo, ni en el reporte). Candidatas a eliminación. |
| **Measures** | `tables.json` → `measure_count` | Medidas DAX definidas en esta tabla. |
| **Hierarchies** | `tables.json` → `hierarchy_count` | Jerarquías de usuario definidas en esta tabla. |
| **Description** | `tables.json` → `description` | Descripción de la tabla (del TMDL, campo `///`). |

### 3.2 Filtro de auto date/time

Checkbox activado por defecto que oculta las tablas `LocalDateTable_*` y
`DateTableTemplate_*`. Estas tablas son generadas automáticamente por
Power BI cuando "Auto date/time" está habilitado y típicamente no son
relevantes para el análisis del modelo de negocio.

### 3.3 Nota al pie

> "**Role (inferred)** is a heuristic classification (fact, dimension…).
> **Definition** is how the table is declared in TMDL (partition source,
> calculation group, field parameter). Column usage comes from the
> Uso y dependencias section."

---

## 4. Relaciones

**Propósito:** vista tabular de todas las relaciones entre tablas del
modelo semántico.

Fuente: `relationships.json` (generado por `parse_relationships.py`).

### 4.1 Tabla de relaciones

| Columna | Descripción |
| --- | --- |
| **From** | Tabla de origen de la relación (lado "muchos" en M:1). |
| **Column (from)** | Columna clave en la tabla de origen. |
| **To** | Tabla de destino (lado "uno" en M:1). |
| **Column (to)** | Columna clave en la tabla de destino. |
| **Cardinality** | Tipo de relación: `M:1` (many-to-one), `1:1` (one-to-one), `M:M` (many-to-many). |
| **Active** | `Yes` si la relación está activa; `No` si es inactiva (requiere `USERELATIONSHIP()` para activarse). |

---

## 5. Medidas

**Propósito:** catálogo completo de medidas DAX del modelo con su rol,
complejidad, uso y formato.

Fuente: `measures.json` (generado por `parse_measures.py` + enriquecido
por `parse_references.py`).

### 5.1 Tabla de medidas

| Columna | Fuente | Descripción |
| --- | --- | --- |
| **Measure** | `name` | Nombre de la medida DAX. |
| **Table** | `table` | Tabla propietaria de la medida. |
| **Usage status** | `usage_status` | Estado de uso determinado por el análisis de referencias (ver sección [Uso y dependencias](#6-uso-y-dependencias)). Valores: `REPORT`, `INDIRECT`, `MODEL_ONLY`, `UNUSED`. |
| **Role** | `architectural_role` | Rol arquitectónico en la cadena de dependencias: `FOUNDATION` (base, sin dependencias), `BASE` (pocas dependencias), `INTERMEDIATE` (conecta capas), `LEAF` (terminal, usada en visuales). |
| **Complexity** | `complexity_score` | Score de complejidad (1–10) calculado por `dax_lexer.py`. Factores: número de funciones, profundidad de anidación, cantidad de referencias, uso de iteradores, variables y patrones avanzados. |
| **Referenced by** | `dependents_count` | Cuántas otras medidas dependen de esta medida. |
| **References** | `dependencies` (longitud) | A cuántas otras medidas referencia esta medida en su expresión. |
| **Visuals affected** | `blast_radius.visuals` | Número de visuales del reporte que se afectarían si esta medida cambia (impacto transitivo). |
| **Format string** | `has_format` / `has_dynamic_format_string` | `Yes` si tiene `formatString` explícito, `Dynamic` si usa `formatString` dinámico, `No` si no tiene formato definido. |

### 5.2 Notas al pie

> **Usage status** and **Visuals affected** are explained in the
> **Uso y dependencias** section.

---

## 6. Uso y dependencias

**Propósito:** cómo se usan columnas y medidas en el modelo y en el
informe, y qué depende de qué. Es la base del análisis de impacto antes
de modificar un objeto.

Fuente: `references.json` (generado por `parse_references.py` +
`parse_report_references.py`).

### 6.1 Distribución por estado de uso

Tabla que cruza estados de uso con medidas y columnas:

| Estado | Significado |
| --- | --- |
| **REPORT** | El objeto se usa directamente en el reporte (visual, filtro, slicer, bookmark, formato condicional, drillthrough, tooltip, mobile layout). |
| **INDIRECT** | El objeto no aparece directamente en el reporte, pero llega a él a través de otras medidas o columnas que sí tienen uso directo. |
| **MODEL_ONLY** | El objeto se usa solo dentro del modelo (relaciones, `sortByColumn`, jerarquías, RLS, field parameters, calculation items) pero no tiene consumidores en el reporte. |
| **UNUSED** | No se encontró ningún consumidor en DAX, en el modelo ni en el reporte. Candidato a eliminación. |

> **Limitación:** otros reportes conectados al mismo modelo semántico no
son visibles. Un objeto marcado como `UNUSED` puede estar en uso en
otro reporte.

### 6.2 Métricas de dependencias

Tres KPIs:

| KPI | Descripción |
| --- | --- |
| **Longest measure chain** | Profundidad máxima de la cadena de dependencias entre medidas (ej. `Base Sales → Adjusted Sales → YTD Sales` = 3). El tooltip muestra la cadena completa. Cadenas muy largas dificultan el mantenimiento. |
| **Circular references** | Número de ciclos detectados en el grafo de dependencias. Un ciclo indica una referencia circular entre medidas (error en el modelo). |
| **Unresolved DAX references** | Referencias en expresiones DAX que no pudieron resolverse a una medida o columna conocida. |

### 6.3 Object explorer

Explorador interactivo que permite filtrar por tipo de objeto (Measures /
Columns) y por estado de uso.

Columnas del explorer:

| Columna | Descripción |
| --- | --- |
| **Object** | Nombre del objeto con formato `[Measure] — Table` o `Table[Column]`. |
| **Status** | Estado de uso (`REPORT`, `INDIRECT`, `MODEL_ONLY`, `UNUSED`). |
| **Direct report uses** | Número de consumidores directos en el reporte (visuales, filtros, slicers, etc.). |
| **Visuals affected** | Total de visuales impactados (directo + transitivo a través de dependencias). |
| **Pages affected** | Páginas del reporte afectadas. |
| **Measures affected** | Medidas que dependen transitivamente de este objeto. |
| **Used as** | Tipos de consumidores con conteo, ej. "Visual field (3), Slicer (1), Page-level filter (2)". |

### 6.4 Detalle de consumidores

Al seleccionar un objeto, se despliega su lista de consumidores:

| Campo | Descripción |
| --- | --- |
| **Consumer type** | Tipo de consumidor. Categorías: Measure (DAX), Calculated column (DAX), Relationship key, Sort by column, Hierarchy level, Visual field, Slicer, Visual-level filter, Page-level filter, Report-level filter, Drillthrough filter, Tooltip page filter, Conditional formatting, Bookmark, Mobile layout, entre otros. |
| **Consumer** | Nombre del consumidor específico (ej. nombre de la medida, nombre del visual). |
| **DAX context** | Contexto de uso dentro de la expresión DAX: `filter` (argumento de CALCULATE/FILTER), `iterator` (SUMX, AVERAGEX), `USERELATIONSHIP`, `TREATAS`, `aggregation`, etc. |
| **Page** | Página del reporte donde se consume (si aplica). |
| **Role** | Rol de seguridad donde se consume (si es un filtro RLS). |

### 6.5 Secciones expandibles

#### Referencias circulares
Lista de ciclos detectados, con la cadena circular completa. Solo aparece
si hay ciclos.

#### Limitaciones
Listado de las limitaciones conocidas del análisis de referencias.

---

## 7. Estructura del modelo

**Propósito:** análisis estructural profundo del modelo TMDL. Muestra
configuración del modelo, roles de seguridad, jerarquías, grupos de
cálculo, parámetros de campo, perspectivas, traducciones y hallazgos
estructurales.

Fuente: `model_structure.json` (generado por `parse_model_structure.py`).

### 7.1 KPIs de configuración (fila superior)

| KPI | Descripción |
| --- | --- |
| **Auto date/time** | `Enabled` / `Disabled` / `Not defined`. Si está habilitado, Power BI genera tablas de fecha automáticas por cada columna de tipo fecha, inflando el modelo. |
| **Auto date/time tables** | Conteo de tablas `LocalDateTable_*` y `DateTableTemplate_*` generadas. |
| **Implicit measures** | `Blocked` / `Allowed`. Si `discourageImplicitMeasures` está activo, los usuarios no pueden arrastrar columnas numéricas para agregar automáticamente (buena práctica). |
| **Culture** | Configuración regional del modelo (ej. `es-CO`, `en-US`). |

### 7.2 KPIs de configuración (fila inferior)

| KPI | Descripción |
| --- | --- |
| **Security roles** | Número de roles RLS/OLS definidos. El tooltip muestra cuántos tienen filtros de fila (RLS) y cuántos tienen seguridad a nivel de objeto (OLS). |
| **User hierarchies** | Jerarquías definidas por el modelador (no las auto-generadas). |
| **Calculation groups** | Grupos de cálculo que permiten reutilizar lógica de negocio temporal (YTD, QTD, PY). |
| **Field parameters** | Parámetros de campo que permiten al usuario cambiar dinámicamente qué medida o dimensión se muestra. |

### 7.3 Hallazgos estructurales

Tabla filtrable de hallazgos estructurales con código `ST-*`. Cada hallazgo
incluye:

| Campo | Descripción |
| --- | --- |
| **Rule** | Código del hallazgo (ej. `ST-001`). |
| **Severity** | `CRITICAL`, `WARNING` o `INFO`. |
| **Category** | Área del hallazgo: configuración, columnas, relaciones, etc. |
| **Table** | Tabla afectada. |
| **Object** | Objeto específico (columna, medida, jerarquía). |
| **Finding** | Descripción del problema detectado. |
| **Recommendation** | Acción correctiva sugerida. |

Los filtros permiten acotar por severidad y/o por código de regla.

### 7.4 Secciones expandibles

#### Auto date/time tables
Detalle del footprint: cuántas tablas generadas, porcentaje del total de
tablas, columnas y jerarquías generadas, relaciones creadas y
recomendación. Lista cada columna fecha y su tabla `LocalDateTable`
asociada.

#### Security roles — RLS / OLS
Por cada rol: nombre, permiso del modelo, conteo de miembros, tablas
aseguradas, expresiones de filtro de fila (RLS) y si tiene seguridad a
nivel de objeto (OLS).

#### User-defined hierarchies
Por cada jerarquía: tabla, nombre, niveles (en orden) y si está oculta.

#### Calculation groups
Por cada grupo: tabla contenedora, precedencia, conteo de items y nombres
de los items de cálculo.

#### Field parameters
Por cada parámetro: tabla, número de opciones, objetos distintos
referenciados y lista de campos referenciados (`Tabla[Objeto]`).

#### Perspectives and translations
**Perspectivas:** nombre y cantidad de tablas incluidas.
**Traducciones:** cultura (ej. `es-CO`), captions traducidos,
descripciones traducidas, display folders traducidos y si tiene
metadata lingüística.

#### Metadata property coverage
Cobertura de propiedades de documentación del modelo. Por cada tipo de
objeto (tablas, columnas, medidas): propiedad, conteo y porcentaje.
Ejemplo: "Columns — Description: 45 (32%)". Indica qué tan documentado
está el modelo.

---

## 8. Cumplimiento

**Propósito:** reporte de cumplimiento del modelo a partir del resultado
de scoring. Es el documento principal para auditoría y gobierno.

Fuente: `compliance_report.md` (generado por `ComplianceReportGenerator`).
Si el archivo no existe, la sección muestra la puntuación y el grado con un
listado simple de issues.

### 8.1 Estructura del reporte

1. **Encabezado:** proyecto, workspace, tipo de esquema, fecha y
   versión del framework.
2. **Global Score:** `Score/100 — Grade {A–F}` con ícono visual.
3. **Tabla de dimensiones:**

   | Dimensión | Peso | Qué evalúa |
   | --- | --- | --- |
   | **Model Health** | 35% | Relaciones, tablas aisladas, cardinalidad M:M, bidireccionales, claves de texto, columnas calculadas en hechos, clasificación y topología del esquema. |
   | **DAX Quality** | 25% | FILTER sobre tabla completa, medidas complejas sin VAR, iteradores anidados, medidas sin formato, lógica duplicada, medidas fuera de tabla dedicada, profundidad de nesting. |
   | **Report Design** | 25% | Densidad de visuales por página, slicers sobre columnas de hechos, visuales ocultos, drillthrough, patrones de navegación. |
   | **Governance** | 15% | RLS/OLS, convenciones de nombres (fact\_, dim\_, bridge\_), descripciones de medidas, dueño del reporte. |

4. **Critical Issues:** problemas que bloquean deployment.
5. **Warnings:** problemas a resolver antes del siguiente sprint.
6. **Information:** mejoras recomendadas.
7. **Breakdown:** detalle de penalizaciones y bonificaciones por
   dimensión con puntos deducidos/sumados.
8. **Unused measures:** candidatos a limpieza.
9. **Recommendations:** acciones correctivas priorizadas.
10. **Footer:** timestamp y versión.

### 8.2 Penalizaciones y bonificaciones (de rules.yaml)

#### Model Health
| Regla | Tipo | Detalle |
| --- | --- | --- |
| No relationships | Penalización (−35) | Varias tablas sin relaciones definidas. |
| Isolated tables | Penalización (ratio × 30, max −25) | Tablas no conectadas a ninguna relación. |
| No fact table | Penalización (−20) | Hay relaciones pero ninguna tabla clasificada como hecho. |
| Many-to-many | Penalización (−5/rel, max −15) | Relaciones M:M. |
| Bidirectional | Penalización (−3/rel, max −10) | Relaciones con filtro cruzado bidireccional. |
| Inactive relationships | Penalización (−2/rel, max −8) | Relaciones inactivas sin USERELATIONSHIP documentado. |
| String keys | Penalización (−3/tabla, max −15) | Claves de relación de tipo texto (deben ser surrogate integer). |
| Calculated columns in facts | Penalización (−2/col, max −10) | Columnas calculadas en tablas de hechos. |
| Low confidence classification | Penalización (−2/tabla, max −10) | Clasificación ambigua (confianza < 60%). |
| Clean dimensional model | Bonus (+5) | Modelo dimensional bien estructurado (fact + dims + relaciones). |
| Bridge tables present | Bonus (+2/tabla, max +5) | Tablas bridge para resolución M:M. |
| High classification confidence | Bonus (+5) | Alta confianza (> 85%) en todas las clasificaciones. |

Techo por tipo de esquema: STAR=100, GALAXY=95, SNOWFLAKE=90,
DIMENSIONAL=85, FLAT=70, DISCONNECTED=60.

#### DAX Quality
| Regla | Tipo | Detalle |
| --- | --- | --- |
| FILTER over full table | Penalización (−8/medida, max −20) | `FILTER(Tabla, ...)` sobre tabla completa. |
| No VAR in complex measure | Penalización (−5/medida, max −15) | Medida compleja (≥3 expresiones repetidas) sin VAR. |
| Nested iterators | Penalización (−6/medida, max −12) | Iteradores anidados (SUMX dentro de SUMX). |
| Measure without format | Penalización (−2/medida, max −10) | Medida sin `formatString` explícito. |
| Duplicate logic | Penalización (−4/par, max −12) | Lógica duplicada entre medidas (similitud ≥ 85%). |
| Measures outside dedicated table | Penalización (−3/medida, max −10) | Medidas definidas fuera de tabla `_Measures`. |
| All measures in dedicated table | Bonus (+8) | Todas las medidas están en tabla dedicada. |
| Good VAR adoption | Bonus (+5) | ≥70% de medidas complejas usan VAR. |

#### Report Design
| Regla | Tipo | Detalle |
| --- | --- | --- |
| Excessive visuals per page | Penalización (−2/visual sobre 8, max −15) | Más de 8 visuales/página (crítico > 12). |
| Slicers on fact columns | Penalización (−5/slicer, max −15) | Slicer vinculado a columna de tabla de hechos. |
| Hidden visuals | Penalización (−3/visual, max −9) | Visuales ocultos que consumen presupuesto de consultas. |
| No drillthrough pages | Penalización (−8) | Tablas de detalle mostradas en línea sin drillthrough. |
| Summary + drillthrough pattern | Bonus (+8) | Patrón navegación: página resumen + drillthrough. |
| Slicers from dimensions only | Bonus (+5) | Todos los slicers vinculados a columnas de dimensiones. |

#### Governance
| Regla | Tipo | Detalle |
| --- | --- | --- |
| No RLS defined | Penalización (−20) | Sin RLS en modelo con datos potencialmente sensibles. |
| Static RLS overuse | Penalización (−3/rol sobre 5, max −12) | Demasiados roles estáticos (considerar RLS dinámico). |
| RLS filter on string column | Penalización (−4/rol, max −12) | Filtro RLS sobre columna de texto. |
| Naming violations | Penalización (−2/tabla, max −10) | Nombre de tabla sin convención fact\_, dim\_, bridge\_. |
| No description on measures | Penalización (−8) | >50% de medidas sin descripción. |
| No report owner | Penalización (−5) | Reporte sin dueño identificado en metadatos. |
| Dynamic RLS implemented | Bonus (+10) | RLS dinámico con `USERPRINCIPALNAME()`. |
| Consistent naming | Bonus (+8) | Todas las tablas siguen convención de nombres. |

---

## 9. Documentación

**Propósito:** documentación del modelo lista para descargar, copiar o
pegar en Confluence. Se genera en Markdown y ofrece tres documentos,
seleccionables con un radio button.

Fuente: `executive_report.build_markdown()` y los generadores de `report/`.

### 9.1 Resumen ejecutivo

Documento breve con la puntuación, la nota y el estado por área (Modelo,
Cálculos (DAX), Informe, Gobierno) con sus semáforos, y los indicadores clave. No
incluye acciones ni prioridades: es una fotografía del estado del modelo.

### 9.2 Documentación técnica

Generado por `TechnicalDocumentationGenerator`. Documento ejecutivo
conciso (5–15 páginas). Incluye:

- Descripción general del modelo y estadísticas clave.
- Endpoints / fuentes de datos.
- Mapeo de tablas por tipo (FACT, DIMENSION, BRIDGE, CALCULATION,
  PARAMETER) con listado.
- Composición de tablas: nombre, tipo, columnas, medidas, descripción.
- Relaciones: tabla origen, columna, tabla destino, columna,
  cardinalidad.
- Medidas no usadas y páginas del reporte con conteo de visuales.
- Visualizaciones (ver 9.6).

Formato limpio para copiar/pegar.

### 9.3 Documentación extendida

Generado por `ExtendedDocumentationGenerator`. Análisis profundo
(20–50 páginas). Incluye todo lo del resumen técnico más:

- Tabla de contenidos.
- Clasificación detallada de cada tabla con razonamiento heurístico
  y nivel de confianza.
- Análisis de medidas con complejidad y snippet DAX.
- Detalle de columnas por tabla (nombre, tipo, calculada, clave).
- Uso de columnas en el modelo y en el informe.
- Calidad de datos del modelo.
- Visualizaciones (ver 9.6), después del resumen general.

Dirigido a analistas de datos, modeladores y arquitectos.

### 9.6 Visualizaciones

Gráficos generados por `visualizers/` y embebidos en la documentación técnica
y en la extendida, en este orden:

| Gráfico | Qué muestra |
|---|---|
| **Relationship Diagram** | Grafo de relaciones entre tablas (PNG y HTML interactivo). |
| **Schema Distribution** | Distribución de tablas por tipo de esquema. |
| **Complexity & Performance Profile** | Mapa de calor de complejidad de medidas. |
| **Column Data Types** | Distribución de tipos de dato de las columnas. |
| **Measure Reference Network** | Grafo de referencias entre medidas (PNG y HTML interactivo). |

Cada gráfico se incluye como imagen. Cuando existe la versión HTML, se añade
un enlace a la versión interactiva. En la vista previa, los gráficos aparecen
debajo de los documentos, con la versión interactiva en un desplegable.

### 9.4 Descarga y copia

- **⬇️ Descargar en Markdown:** guarda el documento seleccionado como `.md`.
- **📋 Texto en Markdown:** bloque con el código fuente del documento y
  botón de copia en la esquina superior derecha.
- **👀 Vista previa:** renderiza el documento tal como se verá.

### 9.5 Errores de documentación

Si algún generador falla, el error se muestra como aviso al inicio de la
sección sin bloquear los demás documentos.

---

## Apéndice: Flujo de la vista previa

```text
Proyecto (.pbip / .zip)
  │
  ▼
parsers/                 tablas, relaciones, medidas, páginas, referencias,
  │                      estructura del modelo, Power Query, almacenamiento,
  │                      linaje, validación
  ▼
enrichment/              clasificación de tablas (reglas + IA opcional)
  │
  ▼
scoring/                 puntuación, nota y dimensiones
  │
  ▼
insights/                indicadores clave y resumen ejecutivo (Markdown)
  │
  ▼
visualizers/             gráficos PNG y HTML interactivos (graphs/)
  │
  ▼
report/                  documentación técnica, extendida y compliance_report.md
  │
  ▼
Vista previa (app.py)
  1. Resumen                 ← scoring, indicadores, validación
  2. Origen de los datos     ← linaje, Power Query, almacenamiento
  3. Tablas                  ← tables, classifications, references
  4. Relaciones              ← relationships
  5. Medidas                 ← measures
  6. Uso y dependencias      ← references
  7. Estructura del modelo   ← model_structure
  8. Cumplimiento            ← compliance_report.md
  9. Documentación           ← executive report, técnica, extendida
```

---

*Generado a partir del código fuente de Power BI Project Analyzer v1.0.0*
