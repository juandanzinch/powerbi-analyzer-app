#!/usr/bin/env python3
"""
Textos en español del catálogo de hallazgos.

``catalog.py`` define cada hallazgo (área, prioridad, esfuerzo) con textos
base en inglés y, al importarse, aplica estas traducciones. Si un código
nuevo no tiene traducción aquí, se muestra el texto base.

Formato: sección -> código -> (título singular, título plural, por qué, cómo).
``{n}`` es el número de objetos afectados.
"""

TEXTS = {
    "REFERENCES": {
        "UNUSED_MEASURES": (
            "1 medida no se usa en ningún sitio: puedes borrarla",
            "{n} medidas no se usan en ningún sitio: puedes borrarlas",
            "No aparecen en ningún visual, filtro ni en otra medida. Las medidas sin uso hacen el modelo "
            "más difícil de entender y de mantener.",
            "Revisa la lista, confirma que ningún otro informe conectado a este modelo las usa y bórralas "
            "en Power BI Desktop."),
        "UNUSED_COLUMNS": (
            "1 columna no se usa nunca: quitarla hace el modelo más pequeño",
            "{n} columnas no se usan nunca: quitarlas hace el modelo más pequeño y rápido",
            "Cada columna ocupa memoria y tiempo de actualización aunque nadie la use. Ocultarla no ahorra nada.",
            "Quítalas en Power Query (no basta con ocultarlas), después de confirmar que ningún otro informe "
            "conectado a este modelo las usa."),
        "BROKEN_FIELDS": (
            "1 campo del informe apunta a algo que ya no existe",
            "{n} campos del informe apuntan a cosas que ya no existen",
            "El campo se renombró o se borró en el modelo. Los visuales, filtros o marcadores que lo usan "
            "muestran errores o valores vacíos.",
            "Abre las páginas afectadas y sustituye o quita el campo, o recupera el objeto renombrado en el modelo."),
        "CYCLES": (
            "1 grupo de medidas depende de sí mismo en bucle",
            "{n} grupos de medidas dependen de sí mismos en bucle",
            "Las medidas que se usan entre sí en círculo no se pueden calcular y muestran errores.",
            "Rompe el bucle para que cada medida use solo medidas que no la usen a ella."),
        "DUPLICATES": (
            "1 grupo de medidas repite la misma lógica",
            "{n} grupos de medidas repiten la misma lógica",
            "Cuando cambia la lógica hay que actualizar todas las copias. Con el tiempo se desalinean y dan "
            "cifras distintas para lo mismo.",
            "Deja una medida base y haz que las demás la usen, o borra las copias."),
    },
    "DAX_PATTERNS": {
        "DAX001": (
            "1 medida filtra una tabla entera, y eso es lento",
            "{n} medidas filtran una tabla entera, y eso es lento",
            "Filtrar una tabla completa obliga a Power BI a recorrer todas sus filas y columnas. En tablas "
            "grandes es una de las causas más habituales de visuales lentos.",
            "Filtra solo la columna que necesitas, por ejemplo CALCULATE([Ventas], 'Producto'[Color] = \"Rojo\")."),
        "DAX002": (
            "1 medida ejecuta un bucle dentro de otro bucle",
            "{n} medidas ejecutan un bucle dentro de otro bucle",
            "Los iteradores anidados (SUMX dentro de SUMX...) multiplican el trabajo fila a fila y hacen "
            "lentos los informes.",
            "Calcula la parte interior una sola vez en una variable (VAR) o en una medida aparte."),
        "DAX003": (
            "1 medida compleja repite cálculos en vez de usar variables",
            "{n} medidas complejas repiten cálculos en vez de usar variables",
            "La misma parte de la lógica se calcula varias veces: más lento y más difícil de leer.",
            "Guarda las partes repetidas en variables con VAR ... RETURN."),
        "DAX004": (
            "1 medida usa muchos IF anidados",
            "{n} medidas usan muchos IF anidados",
            "Las cadenas largas de IF son difíciles de leer y es fácil equivocarse al cambiarlas.",
            "Reescríbelas con SWITCH(TRUE(), condición1, resultado1, condición2, resultado2, ...)."),
        "DAX005": (
            "1 medida divide con '/' en vez de DIVIDE",
            "{n} medidas dividen con '/' en vez de DIVIDE",
            "Cuando el denominador es cero, el usuario ve un error o «Infinito» en lugar de un valor vacío.",
            "Usa DIVIDE(numerador, denominador)."),
        "DAX006": (
            "1 medida oculta errores con IFERROR / ISERROR",
            "{n} medidas ocultan errores con IFERROR / ISERROR",
            "Estas funciones ralentizan los cálculos y pueden esconder problemas reales en los datos.",
            "Evita el error en origen, por ejemplo con DIVIDE o con una condición que compruebe el dato."),
        "DAX007": (
            "1 medida suma sobre una tabla filtrada (SUMX(FILTER(...)))",
            "{n} medidas suman sobre una tabla filtrada (SUMX(FILTER(...)))",
            "Este patrón suele ser más lento que dejar que CALCULATE aplique el filtro.",
            "Usa CALCULATE(SUM(...), <condición sobre una columna>)."),
        "DAX008": (
            "1 medida cuenta valores distintos por el camino largo",
            "{n} medidas cuentan valores distintos por el camino largo",
            "COUNTROWS(VALUES(...)) da lo mismo que DISTINCTCOUNT pero es menos claro.",
            "Usa DISTINCTCOUNT(Tabla[Columna])."),
        "DAX009": (
            "1 medida no tiene formato de número",
            "{n} medidas no tienen formato de número",
            "Los usuarios ven cifras en bruto (demasiados decimales, sin %, sin moneda) y cada visual puede "
            "mostrarlas de una forma distinta.",
            "Define un formato en cada medida (por ejemplo #,0 o 0,0 %) en sus propiedades."),
        "DAX010": (
            "1 medida quita filtros que no hace falta quitar",
            "{n} medidas quitan filtros que no hace falta quitar",
            "Los ALL / REMOVEFILTERS de más hacen el cálculo más lento y su resultado más difícil de prever.",
            "Quita el ALL sobrante: una condición sobre una columna dentro de CALCULATE ya sustituye ese filtro."),
        "CC001": (
            "1 columna calculada podría crearse en Power Query",
            "{n} columnas calculadas podrían crearse en Power Query",
            "Las columnas creadas en Power Query (o en el origen) se comprimen mejor y no hay que volver a "
            "calcularlas tras cada actualización.",
            "Lleva la lógica a Power Query o al origen (por ejemplo, una vista SQL)."),
        "CC002": (
            "1 columna calculada debería ser probablemente una medida",
            "{n} columnas calculadas deberían ser probablemente medidas",
            "Guardan un valor por fila (ocupando memoria) pero nunca se usan para segmentar, filtrar ni relacionar.",
            "Sustitúyelas por medidas."),
    },
    "STRUCTURE": {
        "ST-TBL-01": (
            "La fecha/hora automática está activada y crea tablas de fechas ocultas",
            "La fecha/hora automática está activada y crea tablas de fechas ocultas",
            "Power BI añade una tabla de fechas oculta por cada columna de fecha, lo que aumenta el tamaño "
            "del modelo.",
            "Desactívala en Power BI Desktop (Archivo > Opciones > Archivo actual > Carga de datos > "
            "Inteligencia de tiempo) y usa una única tabla de fechas compartida."),
        "ST-MDL-01": (
            "Los usuarios pueden crear sus propios totales arrastrando columnas (medidas implícitas)",
            "Los usuarios pueden crear sus propios totales arrastrando columnas (medidas implícitas)",
            "Al arrastrar columnas numéricas a un visual se obtienen sumas o promedios que pueden ser "
            "incorrectos, por ejemplo una suma de precios.",
            "Activa «Desaconsejar medidas implícitas» en las propiedades del modelo y ofrece medidas explícitas."),
        "ST-TBL-02": (
            "Ninguna tabla está marcada como tabla de fechas",
            "Ninguna tabla está marcada como tabla de fechas",
            "Los cálculos de tiempo como «año hasta la fecha» o «año anterior» pueden dar resultados incorrectos.",
            "Marca tu calendario como tabla de fechas (Herramientas de tabla > Marcar como tabla de fechas)."),
        "ST-SEC-01": (
            "Algunos roles de seguridad no restringen ningún dato",
            "Algunos roles de seguridad no restringen ningún dato",
            "Los miembros de estos roles ven todas las filas, y puede que no sea lo que se pretendía.",
            "Añade filtros a estos roles o bórralos si no hacen falta."),
        "ST-COL-01": (
            "1 relación usa una clave de texto",
            "{n} relaciones usan claves de texto",
            "Las claves de texto ocupan más memoria y hacen las relaciones más lentas que las claves numéricas.",
            "Usa claves numéricas enteras (claves suplentes) en las relaciones."),
        "ST-COL-02": (
            "1 columna de fecha guarda también la hora",
            "{n} columnas de fecha guardan también la hora",
            "Guardar una hora que nunca se usa aumenta el tamaño y puede romper el enlace con la tabla de fechas.",
            "Cambia el tipo de la columna a Fecha en Power Query."),
        "ST-COL-03": (
            "1 columna decimal se muestra siempre sin decimales",
            "{n} columnas decimales se muestran siempre sin decimales",
            "Guardar decimales que nunca se muestran desperdicia memoria.",
            "Cambia el tipo a Número entero o a Número decimal fijo."),
        "ST-COL-04": (
            "1 columna de importes usa el tipo decimal genérico",
            "{n} columnas de importes usan el tipo decimal genérico",
            "El tipo Número decimal fijo es más preciso y ocupa menos para importes de dinero.",
            "Cambia el tipo a Número decimal fijo."),
        "ST-COL-05": (
            "1 columna de ID se suma por defecto",
            "{n} columnas de ID se suman por defecto",
            "Quien arrastra la columna a un visual ve un total de IDs sin sentido.",
            "Pon «Resumir por» en Ninguno en las columnas de ID y de clave."),
        "ST-COL-06": (
            "Algunas columnas están repetidas en varias tablas",
            "Algunas columnas están repetidas en varias tablas",
            "Los usuarios no saben qué copia usar, y las copias desperdician memoria.",
            "Deja el atributo solo en su tabla de dimensión."),
        "ST-COL-07": (
            "1 columna sin uso tiene probablemente muchos valores distintos (cara en memoria)",
            "{n} columnas sin uso tienen probablemente muchos valores distintos (caras en memoria)",
            "Las columnas como IDs, fechas con hora o textos libres son las que más memoria ocupan.",
            "Quítalas en Power Query si no hacen falta."),
        "ST-COL-08": (
            "Columnas ocultas siguen creando jerarquías de navegación",
            "Columnas ocultas siguen creando jerarquías de navegación en {n} tablas",
            "Eso añade memoria y procesamiento para columnas que nadie explora.",
            "Pon «Disponible en MDX» en falso en las columnas ocultas."),
        "ST-COL-09": (
            "1 columna se ordena por una columna que no existe",
            "{n} columnas se ordenan por columnas que no existen",
            "La ordenación falla y puede que el modelo no cargue bien.",
            "Corrige la opción «Ordenar por columna» de estas columnas."),
        "ST-HIE-01": (
            "1 jerarquía usa columnas que no existen",
            "{n} jerarquías usan columnas que no existen",
            "Estas jerarquías están rotas para los usuarios.",
            "Actualiza o quita los niveles que faltan."),
        "ST-CG-01": (
            "1 grupo de cálculo está vacío",
            "{n} grupos de cálculo están vacíos",
            "Un grupo de cálculo vacío no hace nada, pero confunde a los usuarios y puede ralentizar consultas.",
            "Añade elementos de cálculo o borra el grupo."),
        "ST-FP-01": (
            "1 parámetro de campo apunta a campos que ya no existen",
            "{n} parámetros de campo apuntan a campos que ya no existen",
            "Los usuarios que eligen esas opciones obtienen errores.",
            "Actualiza el parámetro de campo con los nombres de campo actuales."),
    },
    "POWER_QUERY": {
        "PQ001": (
            "1 consulta carga los datos en memoria demasiado pronto (Buffer)",
            "{n} consultas cargan los datos en memoria demasiado pronto (Buffer)",
            "Después de un paso Buffer la base de datos ya no puede hacer el trabajo (se rompe el query "
            "folding) y las actualizaciones son más lentas.",
            "Quita Table.Buffer / List.Buffer salvo que sea realmente necesario."),
        "PQ002": (
            "1 consulta llama a una función fila a fila",
            "{n} consultas llaman a una función fila a fila",
            "Llamar a una función o a otra consulta por cada fila hace las actualizaciones muy lentas.",
            "Haz el cálculo en el origen (por ejemplo, una vista SQL) o usa una combinación (merge)."),
        "PQ003": (
            "1 consulta combina datos de orígenes distintos",
            "{n} consultas combinan datos de orígenes distintos",
            "Los orígenes no pueden hacer la unión, así que se descargan todos los datos y se combinan en "
            "local: actualizaciones lentas.",
            "Combina los datos en el sistema de origen, o mantén las dos partes en el mismo origen."),
        "PQ004": (
            "1 consulta SQL personalizada bloquea optimizaciones posteriores",
            "{n} consultas SQL personalizadas bloquean optimizaciones posteriores",
            "Sin EnableFolding=true, los pasos posteriores al SQL se ejecutan en local en vez de en la base "
            "de datos (sin query folding).",
            "Añade [EnableFolding=true] a Value.NativeQuery."),
        "PQ005": (
            "1 consulta auxiliar ya no se usa",
            "{n} consultas auxiliares ya no se usan",
            "Las consultas sobrantes hacen el modelo más difícil de entender.",
            "Bórralas."),
        "PQ006": (
            "1 consulta tiene una lista de pasos muy larga",
            "{n} consultas tienen una lista de pasos muy larga",
            "Las consultas largas son difíciles de mantener y suelen tardar en actualizarse.",
            "Lleva las transformaciones al origen o divide la consulta en consultas intermedias más pequeñas."),
        "PQ007": (
            "1 consulta cargada se reutiliza en otras consultas",
            "{n} consultas cargadas se reutilizan en otras consultas",
            "Cada reutilización vuelve a ejecutar la consulta durante la actualización.",
            "Crea una consulta intermedia (sin cargar) y haz que ambas la referencien."),
    },
    "STORAGE": {
        "SM001": (
            "El modelo mezcla modos de almacenamiento (Import y DirectQuery)",
            "El modelo mezcla modos de almacenamiento (Import y DirectQuery)",
            "Mezclar modos está bien si es intencionado, pero puede limitar relaciones y ralentizar visuales.",
            "Comprueba que cada tabla usa el modo de almacenamiento que querías."),
        "SM002": (
            "1 relación une una tabla Import con una tabla DirectQuery",
            "{n} relaciones unen tablas Import con tablas DirectQuery",
            "Estas relaciones son «limitadas»: más lentas y con algunas restricciones.",
            "Pon el lado Import (normalmente la dimensión) en modo Dual."),
        "SM003": (
            "1 tabla de agregación está visible para los usuarios",
            "{n} tablas de agregación están visibles para los usuarios",
            "Los usuarios pueden usar la tabla resumen directamente y confundirse; Power BI ya la usa solo.",
            "Oculta las tablas de agregación."),
        "SM004": (
            "1 agregación está definida sobre una tabla de detalle que no es DirectQuery",
            "{n} agregaciones están definidas sobre tablas de detalle que no son DirectQuery",
            "Las agregaciones definidas por el usuario solo funcionan si la tabla de detalle está en DirectQuery.",
            "Pasa la tabla de detalle a DirectQuery o quita la agregación."),
        "SM005": (
            "Hay parámetros de actualización incremental que no se usan",
            "Hay parámetros de actualización incremental que no se usan",
            "RangeStart / RangeEnd están definidos pero ninguna tabla usa actualización incremental.",
            "Configura la actualización incremental o borra los parámetros."),
        "SM006": (
            "1 actualización incremental no filtra por rango de fechas",
            "{n} actualizaciones incrementales no filtran por rango de fechas",
            "Cada partición puede cargar todos los datos, lo que duplica filas y ralentiza la actualización.",
            "Filtra la consulta con RangeStart (>=) y RangeEnd (<)."),
        "SM007": (
            "1 tabla usa actualización incremental sobre un origen que no puede filtrar",
            "{n} tablas usan actualización incremental sobre orígenes que no pueden filtrar",
            "Cada partición lee el origen completo, así que la actualización no es más rápida.",
            "Usa para estas tablas un origen que admita query folding (una base de datos)."),
        "SM008": (
            "Los parámetros de actualización incremental tienen un tipo incorrecto",
            "Los parámetros de actualización incremental tienen un tipo incorrecto",
            "RangeStart / RangeEnd deben ser parámetros de tipo Fecha/Hora; si no, la actualización "
            "incremental no funciona.",
            "Cambia los dos parámetros al tipo Fecha/Hora."),
    },
    "SCORING": {
        "No relationships defined between tables": (
            "Las tablas no están conectadas entre sí", "Las tablas no están conectadas entre sí",
            "Sin relaciones, los filtros no pasan de una tabla a otra y los totales pueden ser incorrectos.",
            "Crea relaciones desde las tablas principales (de hechos) hacia las tablas de dimensión."),
        "Unconnected tables (excluding intentional)": (
            "1 tabla no está conectada con el resto del modelo",
            "{n} tablas no están conectadas con el resto del modelo",
            "Los filtros de otras tablas no les afectan, así que los visuales que las mezclan pueden mostrar "
            "cifras incorrectas.",
            "Conéctalas con una relación o bórralas si no hacen falta."),
        "No fact table identified": (
            "Ninguna tabla parece la tabla principal de transacciones (de hechos)",
            "Ninguna tabla parece la tabla principal de transacciones (de hechos)",
            "Sin una tabla de hechos clara, el modelo es más difícil de entender y de consultar con eficiencia.",
            "Organiza el modelo en estrella: una tabla con los números rodeada de tablas de dimensión."),
        "Multiple fact tables without shared dimensions": (
            "Varias tablas de hechos no comparten dimensiones",
            "Varias tablas de hechos no comparten dimensiones",
            "No puedes comparar sus cifras en el mismo visual con un filtro común (fecha, producto...).",
            "Conecta las tablas de hechos a dimensiones compartidas, como Fecha o Cliente."),
        "Many-to-many relationship": (
            "1 relación es de muchos a muchos", "{n} relaciones son de muchos a muchos",
            "Pueden dar totales inesperados y son más lentas que las relaciones de uno a muchos.",
            "Haz que un lado sea único o usa una tabla puente entre las dos tablas."),
        "Bidirectional cross-filter relationship": (
            "1 relación filtra en ambas direcciones", "{n} relaciones filtran en ambas direcciones",
            "Los filtros en doble sentido pueden dar resultados ambiguos y ralentizar los informes.",
            "Ponlas en una sola dirección; si una medida lo necesita, usa CROSSFILTER dentro de esa medida."),
        "Inactive relationship without documented USERELATIONSHIP": (
            "1 relación inactiva no se usa nunca", "{n} relaciones inactivas no se usan nunca",
            "Las relaciones inactivas solo funcionan cuando una medida las activa; si no, solo estorban.",
            "Úsalas en medidas con USERELATIONSHIP o bórralas."),
        "Calculated column in fact table": (
            "1 columna calculada está en una tabla de hechos grande",
            "{n} columnas calculadas están en tablas de hechos grandes",
            "Las tablas de hechos son las más grandes, así que sus columnas calculadas ocupan mucha memoria.",
            "Lleva la lógica a Power Query o al origen, o sustituye las columnas por medidas."),
        "Ambiguous table classification (naming convention issue)": (
            "1 tabla tiene un papel poco claro", "{n} tablas tienen un papel poco claro",
            "Cuesta saber si contienen transacciones (hechos) o descripciones (dimensiones).",
            "Usa nombres claros, por ejemplo «Fact Ventas» o «Dim Cliente»."),
        "Measure defined outside _Measures table": (
            "1 medida está fuera de la tabla de medidas", "{n} medidas están fuera de la tabla de medidas",
            "Las medidas repartidas por muchas tablas son difíciles de encontrar para quien crea informes.",
            "Muévelas a una tabla dedicada a medidas (por ejemplo «_Medidas»)."),
        "Excessive visuals per page": (
            "1 página tiene demasiados visuales", "{n} páginas tienen demasiados visuales",
            "Cada visual lanza su propia consulta: las páginas recargadas tardan en abrir y cuestan de leer.",
            "Deja unos 8 visuales o menos por página y lleva el detalle a páginas de obtención de detalles."),
        "Slicer bound to fact table column (use dimension instead)": (
            "1 segmentación usa una columna de una tabla de hechos grande",
            "{n} segmentaciones usan columnas de tablas de hechos grandes",
            "Las segmentaciones sobre tablas grandes son lentas y pueden mostrar listas de valores incompletas.",
            "Usa la misma columna de la tabla de dimensión."),
        "Hidden visual still consuming query budget": (
            "1 visual oculto sigue lanzando consultas", "{n} visuales ocultos siguen lanzando consultas",
            "Los visuales ocultos se siguen calculando y ralentizan la página.",
            "Borra los visuales ocultos que ya no hagan falta."),
        "Heavy measure repeated across many visuals on same page": (
            "Una medida pesada se repite en muchos visuales de una página",
            "Medidas pesadas se repiten en muchos visuales en {n} páginas",
            "El mismo cálculo costoso se ejecuta muchas veces al abrir la página.",
            "Muéstrala en menos visuales o simplifica la medida."),
        "Detail tables shown inline (use drillthrough instead)": (
            "Hay tablas de detalle en páginas de resumen", "Hay tablas de detalle en páginas de resumen",
            "Las tablas de detalle grandes ralentizan la página y distraen de las cifras clave.",
            "Lleva el detalle a una página de obtención de detalles (drill-through)."),
        "No RLS defined on model with potentially sensitive data": (
            "No hay seguridad a nivel de fila (RLS)", "No hay seguridad a nivel de fila (RLS)",
            "Todos los que tienen acceso al informe ven todas las filas. Comprueba si los datos son sensibles.",
            "Define roles de seguridad que limiten las filas que ve cada usuario."),
        "Too many static RLS roles (consider dynamic RLS)": (
            "Hay muchos roles de seguridad fijos", "Hay muchos roles de seguridad fijos",
            "Un rol por región o equipo es difícil de mantener cuando cambian las personas.",
            "Usa un único rol dinámico basado en el usuario conectado (USERPRINCIPALNAME) y una tabla de "
            "correspondencias."),
        "RLS filter on string column (use integer key instead)": (
            "1 filtro de seguridad usa una columna de texto", "{n} filtros de seguridad usan columnas de texto",
            "Los filtros sobre columnas de texto son más lentos que sobre claves numéricas.",
            "Filtra por una columna de clave numérica."),
        "Table name does not follow fact_/dim_/bridge_ convention": (
            "1 tabla no sigue la convención de nombres", "{n} tablas no siguen la convención de nombres",
            "Unos nombres coherentes hacen el modelo más fácil de recorrer para todos.",
            "Renombra las tablas siguiendo vuestro estándar de nombres."),
        "Most measures lack description (documentation gap)": (
            "La mayoría de las medidas no tiene descripción", "La mayoría de las medidas no tiene descripción",
            "Ni los usuarios ni los desarrolladores pueden saber qué significa cada medida.",
            "Añade descripciones a las medidas: aparecen como ayuda emergente en la lista de campos."),
        "Report has no identified owner in metadata": (
            "El informe no tiene un responsable identificado", "El informe no tiene un responsable identificado",
            "Nadie responde de las dudas, los cambios o las peticiones de acceso.",
            "Registra un responsable para el informe."),
    },
}

STRENGTHS = {
    "clean_dimensional_model": "El modelo sigue una estructura en estrella clara (hechos + dimensiones)",
    "bridge_tables_present": "Los casos de muchos a muchos se resuelven con tablas puente",
    "high_classification_confidence": "Cada tabla tiene un papel claro",
    "all_measures_in_dedicated_table": "Todas las medidas están en una tabla dedicada a medidas",
    "var_usage_rate": "Las medidas complejas usan variables (VAR), así son rápidas y legibles",
    "summary_plus_drillthrough_pattern": "Páginas de resumen con obtención de detalles",
    "slicers_from_dimensions_only": "Las segmentaciones usan tablas de dimensión",
    "dynamic_rls_implemented": "La seguridad a nivel de fila se adapta automáticamente a cada usuario",
    "consistent_naming": "Las tablas siguen una convención de nombres coherente",
}
