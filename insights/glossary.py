#!/usr/bin/env python3
"""
Glosario breve de los términos técnicos que no se pueden evitar.

Cada entrada: término -> (explicación en una o dos frases, alias que lo
detectan dentro de un texto). ``terms_in`` permite mostrar automáticamente
la definición junto a cualquier recomendación que use el término.
"""

from __future__ import annotations

import re
from typing import Dict, List, Tuple

# término: (definición, alias en minúsculas que se buscan en el texto)
GLOSSARY: Dict[str, Tuple[str, Tuple[str, ...]]] = {
    "Medida": (
        "Cálculo con nombre (por ejemplo «Ventas totales») escrito en DAX. Se calcula cuando se "
        "muestra en un visual, según los filtros activos.", ("medida", "medidas")),
    "DAX": (
        "El lenguaje de fórmulas de Power BI con el que se escriben medidas, columnas y tablas calculadas.",
        ("dax",)),
    "Power Query": (
        "El editor de Power BI que conecta con los orígenes de datos y los limpia o transforma "
        "antes de cargarlos. Sus pasos se escriben en lenguaje M.", ("power query", "consulta", "consultas")),
    "Query folding": (
        "«Plegado de consultas»: Power Query traduce sus pasos a una consulta que ejecuta la propia "
        "base de datos. Si se rompe, Power BI descarga todos los datos y los procesa él, y la "
        "actualización es mucho más lenta.", ("query folding", "plegado", "enablefolding", "buffer")),
    "Import": (
        "Modo de almacenamiento en el que Power BI guarda una copia comprimida de los datos y la "
        "actualiza según una programación. Es el modo más rápido para los usuarios.",
        ("import", "importad")),
    "DirectQuery": (
        "Modo en el que Power BI no guarda los datos: consulta el origen cada vez que un usuario "
        "abre o filtra un visual. Datos siempre al día, pero más lento.", ("directquery",)),
    "Dual": (
        "Modo mixto: la tabla funciona como Import o como DirectQuery según lo que convenga en cada "
        "consulta. Se usa en tablas de dimensión que se relacionan con tablas DirectQuery.",
        ("dual",)),
    "Direct Lake": (
        "Modo de Microsoft Fabric que lee directamente los archivos del lakehouse, sin copia ni "
        "consulta al origen.", ("direct lake", "directlake")),
    "Cardinalidad": (
        "Dos significados: (1) en una columna, cuántos valores distintos tiene; mucha cardinalidad "
        "(IDs, fechas con hora, textos libres) ocupa mucha memoria. (2) En una relación, si es de "
        "uno a muchos, uno a uno o muchos a muchos.",
        ("cardinalidad", "valores distintos", "muchos a muchos")),
    "RLS": (
        "«Row-Level Security» o seguridad a nivel de fila: reglas que limitan qué filas puede ver "
        "cada usuario (por ejemplo, solo las ventas de su región).",
        ("rls", "seguridad a nivel de fila", "rol de seguridad", "roles de seguridad", "filtro de seguridad",
         "filtros de seguridad")),
    "Tabla de hechos": (
        "Tabla con las transacciones o números que se suman (ventas, pedidos, movimientos). Suele "
        "ser la más grande del modelo.", ("tabla de hechos", "tablas de hechos", "hechos")),
    "Tabla de dimensión": (
        "Tabla que describe cosas (clientes, productos, fechas) y se usa para filtrar y agrupar "
        "las tablas de hechos.", ("dimensión", "dimensiones", "tabla de búsqueda", "tablas de búsqueda")),
    "Modelo en estrella": (
        "Diseño recomendado: tablas de hechos en el centro, conectadas a tablas de dimensión "
        "alrededor.", ("estrella",)),
    "Relación bidireccional": (
        "Relación en la que los filtros pasan en los dos sentidos. Puede dar totales ambiguos y "
        "hacer el informe más lento.", ("ambas direcciones", "bidireccional", "crossfilter")),
    "Columna calculada": (
        "Columna creada con DAX dentro del modelo. Se guarda fila a fila y ocupa memoria, a "
        "diferencia de una medida.", ("columna calculada", "columnas calculadas")),
    "Medida implícita": (
        "Suma o promedio que Power BI crea solo al arrastrar una columna numérica a un visual. "
        "Puede dar resultados incorrectos (por ejemplo, sumar precios).", ("implícita", "implícitas")),
    "Fecha/hora automática": (
        "Opción de Power BI que crea una tabla de fechas oculta por cada columna de fecha. "
        "Aumenta el tamaño del modelo.", ("fecha/hora automática", "auto date")),
    "Tabla de fechas": (
        "Calendario con un día por fila, marcado como tal en el modelo. Necesario para cálculos "
        "como «año hasta la fecha» o «año anterior».", ("tabla de fechas", "calendario")),
    "Grupo de cálculo": (
        "Conjunto de cálculos reutilizables (por ejemplo «Año anterior», «Acumulado») que se "
        "aplican a cualquier medida.", ("grupo de cálculo", "grupos de cálculo")),
    "Parámetro de campo": (
        "Selector que permite a los usuarios cambiar qué campo o medida muestra un visual.",
        ("parámetro de campo", "parámetros de campo")),
    "Actualización incremental": (
        "Configuración que solo vuelve a cargar los datos recientes en vez de toda la tabla. "
        "Usa los parámetros RangeStart y RangeEnd.", ("actualización incremental", "rangestart")),
    "Agregación": (
        "Tabla resumen que Power BI usa automáticamente para responder más rápido sobre una tabla "
        "de detalle muy grande.", ("agregación", "agregaciones")),
    "Clave suplente": (
        "Número entero sin significado de negocio que identifica cada fila y se usa para "
        "relacionar tablas. Más eficiente que una clave de texto.", ("clave suplente", "claves suplentes",
                                                                   "clave de texto", "claves de texto")),
    "Obtención de detalles": (
        "«Drill-through»: página de detalle a la que se salta desde un visual con clic derecho, "
        "filtrada por lo que se seleccionó.", ("obtención de detalles", "drill-through", "drillthrough")),
    "Linaje": (
        "El camino que siguen los datos: origen → consulta de Power Query → tabla → medida → visual.",
        ("linaje",)),
    "Modelo semántico": (
        "El modelo de datos de Power BI (tablas, relaciones y medidas) al que se conectan uno o "
        "varios informes.", ("modelo semántico",)),
}


def definition(term: str) -> str:
    return GLOSSARY.get(term, ("", ()))[0]


def help_text(*terms: str) -> str:
    """Tooltip with the definition of one or more terms (for ``help=`` parameters)."""
    return "\n\n".join(f"**{t}**: {definition(t)}" for t in terms if t in GLOSSARY)


_PATTERNS = {
    term: re.compile(r"(?<![\w])(" + "|".join(re.escape(a) for a in aliases) + r")", re.IGNORECASE)
    for term, (_, aliases) in GLOSSARY.items()
}
# términos demasiado generales para mostrarlos solos en cada recomendación
_TOO_COMMON = {"Medida", "Power Query", "DAX", "Import"}


def terms_in(*texts: str, include_common: bool = False) -> List[str]:
    """Glossary terms mentioned in the given texts, in glossary order."""
    blob = " ".join(t for t in texts if t)
    out = []
    for term, pat in _PATTERNS.items():
        if not include_common and term in _TOO_COMMON:
            continue
        if pat.search(blob):
            out.append(term)
    return out
