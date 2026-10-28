# Power BI Project Analyzer — Referencia de pestañas

Documentación técnica de cada sub-página (pestaña) que genera la aplicación
al analizar un proyecto Power BI. Se describe qué muestra, de dónde viene
la información, qué significa cada campo y cómo interpretar los resultados.

> **Nota sobre el alcance del análisis.** Todo el análisis es *estructural*:
se basa exclusivamente en las definiciones TMDL y en los archivos de reporte
(PBIR). No se cargan ni perfilan datos reales, por lo que no se reportan
cardinalidades, tamaños en memoria ni latencias de consulta. Las heurísticas
son señales de definición que convienen revisar.

---

## Índice

1. [Summary](#1-summary)
2. [Tables](#2-tables)
3. [Model Structure](#3-model-structure)
4. [Relationships](#4-relationships)
5. [Measures](#5-measures)
6. [References](#6-references)
7. [Visualizations](#7-visualizations)
8. [Compliance](#8-compliance)
9. [Documentation](#9-documentation)

---

## 1. Summary

**Propósito:** visión ejecutiva del estado de salud del modelo semántico.
Es la primera pantalla que ve el usuario tras completar el análisis.

### 1.1 Score y Grade global

| Elemento | Descripción |
| --- | --- |
| **Grade** | Calificación de A a F derivada del score global (0–100). Colores: verde (A/B), naranja (C), rojo (D/F). |
| **Score** | Promedio ponderado de las cuatro dimensiones de scoring (ver sección [Compliance](#8-compliance)). |

Escala de grades:

| Rango | Grade |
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
| **Tables** | `tables.json` | Cantidad total de tablas del modelo semántico (incluye tablas auto date/time). |
| **Relationships** | `relationships.json` | Relaciones definidas entre tablas. |
| **Measures** | `measures.json` | Medidas DAX del modelo. |
| **Pages** | `pages.json` | Páginas del reporte Power BI (solo si el ZIP incluye `*.Report/`). |

### 1.3 Conteo de issues

Tres métricas adicionales (visibles solo si el scoring fue exitoso):

| Métrica | Significado |
| --- | --- |
| **Critical Issues** | Problemas severos que bloquean deployment o afectan la confiabilidad (ej. sin relaciones con varias tablas, FILTER sobre tabla completa). |
| **Warnings** | Problemas que deben resolverse antes del siguiente sprint (ej. tablas aisladas, medidas sin formato). |
| **Info** | Mejoras recomendadas de bajo impacto inmediato (ej. sugerencias de naming). |

### 1.4 Parse Validation

Sección condicional que aparece cuando `parsers/validation.py` detecta
anomalías entre el material TMDL y los resultados parseados. Si la
validación no es confiable, se muestra un banner rojo indicando que el
score puede no ser preciso.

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

## 2. Tables

**Propósito:** inventario completo de tablas del modelo semántico con su
clasificación, composición y estado de uso.

### 2.1 Tabla principal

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

### 2.2 Filtro de auto date/time

Checkbox activado por defecto que oculta las tablas `LocalDateTable_*` y
`DateTableTemplate_*`. Estas tablas son generadas automáticamente por
Power BI cuando "Auto date/time" está habilitado y típicamente no son
relevantes para el análisis del modelo de negocio.

### 2.3 Nota al pie

> "**Role (inferred)** is a heuristic classification (fact, dimension…).
> **Definition** is how the table is declared in TMDL (partition source,
> calculation group, field parameter). Column usage comes from the
> References tab."

---

## 3. Model Structure

**Propósito:** análisis estructural profundo del modelo TMDL. Muestra
configuración del modelo, roles de seguridad, jerarquías, grupos de
cálculo, parámetros de campo, perspectivas, traducciones y hallazgos
estructurales.

Fuente: `model_structure.json` (generado por `parse_model_structure.py`).

### 3.1 KPIs de configuración (fila superior)

| KPI | Descripción |
| --- | --- |
| **Auto date/time** | `Enabled` / `Disabled` / `Not defined`. Si está habilitado, Power BI genera tablas de fecha automáticas por cada columna de tipo fecha, inflando el modelo. |
| **Auto date/time tables** | Conteo de tablas `LocalDateTable_*` y `DateTableTemplate_*` generadas. |
| **Implicit measures** | `Blocked` / `Allowed`. Si `discourageImplicitMeasures` está activo, los usuarios no pueden arrastrar columnas numéricas para agregar automáticamente (buena práctica). |
| **Culture** | Configuración regional del modelo (ej. `es-CO`, `en-US`). |

### 3.2 KPIs de configuración (fila inferior)

| KPI | Descripción |
| --- | --- |
| **Security roles** | Número de roles RLS/OLS definidos. El tooltip muestra cuántos tienen filtros de fila (RLS) y cuántos tienen seguridad a nivel de objeto (OLS). |
| **User hierarchies** | Jerarquías definidas por el modelador (no las auto-generadas). |
| **Calculation groups** | Grupos de cálculo que permiten reutilizar lógica de negocio temporal (YTD, QTD, PY). |
| **Field parameters** | Parámetros de campo que permiten al usuario cambiar dinámicamente qué medida o dimensión se muestra. |

### 3.3 Structural findings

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

### 3.4 Secciones expandibles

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

## 4. Relationships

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

### 4.2 Nota

El grafo interactivo de relaciones está disponible en la pestaña
Visualizations, con nodos por tabla y aristas dirigidas en el sentido
del filtro.

---

## 5. Measures

**Propósito:** catálogo completo de medidas DAX del modelo con métricas
de complejidad, uso y anti-patrones.

Fuente: `measures.json` (generado por `parse_measures.py` + enriquecido
por `parse_references.py`).

### 5.1 Tabla de medidas

| Columna | Fuente | Descripción |
| --- | --- | --- |
| **Measure** | `name` | Nombre de la medida DAX. |
| **Table** | `table` | Tabla propietaria de la medida. |
| **Usage status** | `usage_status` | Estado de uso determinado por el análisis de referencias (ver sección [References](#6-references)). Valores: `REPORT`, `INDIRECT`, `MODEL_ONLY`, `UNUSED`. |
| **Role** | `architectural_role` | Rol arquitectónico en la cadena de dependencias: `FOUNDATION` (base, sin dependencias), `BASE` (pocas dependencias), `INTERMEDIATE` (conecta capas), `LEAF` (terminal, usada en visuales). |
| **Complexity** | `complexity_score` | Score de complejidad (1–10) calculado por `dax_lexer.py`. Factores: número de funciones, profundidad de anidación, cantidad de referencias, uso de iteradores, variables y patrones avanzados. |
| **Referenced by** | `dependents_count` | Cuántas otras medidas dependen de esta medida. |
| **References** | `dependencies` (longitud) | A cuántas otras medidas referencia esta medida en su expresión. |
| **Visuals affected** | `blast_radius.visuals` | Número de visuales del reporte que se afectarían si esta medida cambia (impacto transitivo). |
| **Format string** | `has_format` / `has_dynamic_format_string` | `Yes` si tiene `formatString` explícito, `Dynamic` si usa `formatString` dinámico, `No` si no tiene formato (anti-patrón). |
| **Anti-patterns** | `antipattern_analysis.antipatterns[].code` | Códigos de anti-patrones DAX detectados (ej. `DAX001` = FILTER sobre tabla completa, `DAX005` = `/` en lugar de `DIVIDE`). |

### 5.2 Notas al pie

> "**Usage status** and **Visuals affected** are explained in the
> References tab. The interactive measure reference network is
> available in the Visualizations tab."

---

## 6. References

**Propósito:** análisis completo de referencias de columnas y medidas
a lo largo de todo el modelo y el reporte. Es la pestaña más rica del
analizador y la base del análisis de impacto.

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

### 6.2 Métricas del grafo

Cuatro KPIs:

| KPI | Descripción |
| --- | --- |
| **Longest measure chain** | Profundidad máxima de la cadena de dependencias entre medidas (ej. `Base Sales → Adjusted Sales → YTD Sales` = 3). El tooltip muestra la cadena completa. Cadenas muy largas dificultan el mantenimiento. |
| **Circular references** | Número de ciclos detectados en el grafo de dependencias. Un ciclo indica una referencia circular entre medidas (error en el modelo). |
| **Report fields missing in model** | Campos referenciados por el reporte (visuals, filtros, bookmarks) que no existen en el modelo semántico. Indica renombramientos o eliminaciones que no se propagaron al reporte. |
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

#### DAX anti-patterns
Dos tablas:
1. **Catálogo resumido:** código, nombre del patrón, severidad, cantidad
   de objetos afectados y fix recomendado.
2. **Detalle por hallazgo:** código, severidad, tipo de objeto
   (medida/columna calculada), objeto afectado y detalle específico.

Códigos de anti-patrones reconocidos (DAX001–DAX010):

| Código | Patrón |
| --- | --- |
| DAX001 | `FILTER()` sobre tabla completa (usar filtro de columna). |
| DAX002 | `IFERROR` / `ISERROR` (ocultan errores). |
| DAX003 | Iteradores anidados (SUMX dentro de SUMX). |
| DAX004 | `COUNTROWS(VALUES())` en lugar de `DISTINCTCOUNT`. |
| DAX005 | División con `/` en lugar de `DIVIDE()`. |
| DAX006 | `SUMX(FILTER(...))` (uso innecesario de iterador + filtro). |
| DAX007 | Medida sin `formatString`. |
| DAX008 | `ALL` potencialmente innecesario. |
| DAX009 | Columna calculada que podría ser medida. |
| DAX010 | Columna calculada que podría hacerse en Power Query. |

#### Calculated column review
Revisión de columnas calculadas con recomendaciones para migrar a medidas
o a Power Query cuando sea apropiado.

#### Duplicate measures
Grupos de medidas con lógica duplicada, clasificados en:
- **Identical logic:** misma expresión exacta tras normalizar
  comentarios, espacios y nombres de variables.
- **Same structure, different literals:** misma estructura DAX pero con
  literales distintos (números, strings). Candidatas a parametrización.

#### Bridge measures
Medidas "puente" por las que pasan muchas cadenas de dependencia.
Cambiar una medida puente tiene alto impacto (alto blast radius).
Muestra dependencias entrantes y salientes.

Si hay ciclos, se listan debajo con la cadena circular completa.

#### Report fields missing from the model
Campos que el reporte referencia pero que no existen en el modelo
semántico. Para cada campo: nombre, ocurrencias, tipo de uso (visual
field, slicer, filtro), páginas afectadas y bookmarks asociados.

#### Limitations
Listado de las limitaciones conocidas del análisis de referencias.

---

## 7. Visualizations

**Propósito:** galería de gráficas generadas a partir de los JSON
intermedios. Cada gráfica que tiene versión HTML ofrece dos sub-tabs:
"Interactive" (grafo vis-network navegable) y "Static" (imagen PNG).

Fuente: archivos en `graphs/`.

### 7.1 Gráficas disponibles

| Gráfica | Archivo(s) | Descripción |
| --- | --- | --- |
| **Relationship graph** | `relationship_graph.png` + `.html` | Topología del modelo: nodos = tablas (coloreadas por rol), aristas = relaciones dirigidas en el sentido del filtro. Resalta relaciones bidireccionales, M:M e inactivas con estilo diferenciado. |
| **Measure reference network** | `measure_dependency.png` + `.html` | Red de dependencias entre medidas. Tamaño del nodo = veces que la medida es referenciada por otras. Grosor de arista = ocurrencias de la referencia. |
| **Complexity & performance profile** | `complexity_heatmap.png` | Heatmap de complejidad por tabla: perfil de riesgo con percentiles dentro del modelo, considerando medidas, columnas calculadas, relaciones y uso de columnas. |
| **Schema distribution** | `schema_distribution.png` | Distribución de tablas y columnas por rol inferido (Fact, Dimension, Bridge…) con nivel de confianza de clasificación. |
| **Column data types** | `datatype_distribution.png` | Mezcla de tipos de datos (Text, Whole number, Decimal, Date/time, Boolean, Binary) del modelo completo y de las tablas más anchas. |

### 7.2 Grafos interactivos (HTML)

Características comunes de los grafos HTML:
- **Zoom y pan** con rueda del mouse o botones.
- **Búsqueda** de nodo por nombre con autocompletado.
- **Highlight de vecinos** al seleccionar un nodo.
- **Panel de detalle** lateral con metadatos del nodo y lista de
  conexiones entrantes/salientes.
- **Filtro por leyenda** (clic en un grupo para ocultarlo/mostrarlo).
- **Exportación a PNG** desde el botón "Export PNG".
- **Funcionan offline** (vis-network embebido).

### 7.3 Errores de visualización

Si alguna gráfica falla (dependencia faltante, datos insuficientes), el
error se muestra como caption al final. Las visualizaciones fallidas no
bloquean el resto del análisis.

---

## 8. Compliance

**Propósito:** reporte de cumplimiento generado como Markdown a partir
del resultado de scoring. Es el documento principal para auditoría y
gobierno.

Fuente: `compliance_report.md` (generado por
`ComplianceReportGenerator`).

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

### 8.3 Fallback

Si `compliance_report.md` no existe, la pestaña muestra el score y grade
en línea con un listado simple de issues.

---

## 9. Documentation

**Propósito:** documentación técnica generada automáticamente del modelo.
Ofrece dos documentos seleccionables vía radio button.

Fuente: generadores en `report/`.

### 9.1 Technical Summary

Generado por `TechnicalDocumentationGenerator`. Documento ejecutivo
conciso (5–15 páginas). Incluye:

- Descripción general del modelo y estadísticas clave.
- Endpoints / fuentes de datos.
- Mapeo de tablas por tipo (FACT, DIMENSION, BRIDGE, CALCULATION,
  PARAMETER) con listado.
- Composición de tablas: nombre, tipo, columnas, medidas, descripción.
- Relaciones: tabla origen, columna, tabla destino, columna,
  cardinalidad.
- Páginas del reporte con conteo de visualizaciones.

Formato limpio para copiar/pegar, sin gráficas.

### 9.2 Extended Analysis

Generado por `ExtendedDocumentationGenerator`. Análisis profundo
(20–50 páginas). Incluye todo lo del resumen técnico más:

- Tabla de contenidos.
- Representaciones visuales embebidas (5 gráficas PNG).
- Clasificación detallada de cada tabla con razonamiento heurístico
  y nivel de confianza.
- Análisis de medidas con complejidad y snippet DAX.
- Detalle de columnas por tabla (nombre, tipo, calculada, clave).
- Calidad del modelo: score del esquema, tipo de esquema, tablas
  huérfanas.

Dirigido a analistas de datos, modeladores y arquitectos.

### 9.3 Errores de documentación

Si algún generador falla, el error se muestra como caption al final
sin bloquear el otro documento.

---

## Apéndice A: Flujo de datos entre pestañas

```text
ZIP upload
  │
  ▼
parsers/
  ├─ relationships.json ──────────────────► Relationships tab
  ├─ pages.json ──────────────────────────► (alimenta References, Scoring)
  ├─ measures.json ───────────────────────► Measures tab
  ├─ tables.json ─────────────────────────► Tables tab
  ├─ references.json ─────────────────────► References tab
  ├─ column_usage.json ───────────────────► (alimenta Model Structure)
  ├─ model_structure.json ────────────────► Model Structure tab
  ├─ datasources.json ────────────────────► (alimenta Documentation)
  ├─ classifications.json ────────────────► (alimenta Tables, Scoring)
  └─ unused_measures.json ────────────────► (alimenta Compliance)
  │
  ▼
scoring/
  └─ scoring_result.json ─────────────────► Summary + Compliance tabs
  │
  ▼
report/
  ├─ TECHNICAL_DOCUMENTATION.md ──────────► Documentation tab
  ├─ powerbi_analysis_<timestamp>.md ─────► Documentation tab
  └─ compliance_report.md ────────────────► Compliance tab
  │
  ▼
visualizers/
  ├─ relationship_graph.png/.html ────────► Visualizations tab
  ├─ measure_dependency.png/.html ────────► Visualizations tab
  ├─ complexity_heatmap.png ──────────────► Visualizations tab
  ├─ schema_distribution.png ─────────────► Visualizations tab
  └─ datatype_distribution.png ───────────► Visualizations tab
```

## Apéndice B: Descarga ZIP

El botón de descarga genera un ZIP por proyecto con la estructura:

```text
ProjectName_analysis.zip
└── ProjectName/
    ├── data/          (11 archivos JSON)
    ├── reports/       (3 documentos Markdown)
    └── graphs/        (5 PNG + 2 HTML interactivos)
```

Algunos archivos pueden no generarse si el proyecto no contiene el
insumo correspondiente o si una dependencia de visualización no está
disponible.

---

*Generado a partir del código fuente de Power BI Project Analyzer v1.0.0*
