#!/usr/bin/env python3
"""
Indicadores clave en porcentaje («64 % de columnas en uso»).

Pura lógica, sin Streamlit. Cada indicador:
    {key, label, part, total, pct, light, help}
Solo se devuelven los indicadores que tienen datos (total > 0).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

_AUTO_DATE_PREFIXES = ("LocalDateTable_", "DateTableTemplate_")
# tablas que no necesitan relaciones: medidas, parámetros, grupos de cálculo...
_NO_RELATIONSHIP_KINDS = {"CALCULATION", "CALCULATION_GROUP", "FIELD_PARAMETER", "PARAMETER", "AUTO_DATE"}

GREEN, AMBER, RED = "green", "amber", "red"


def _auto(table: str) -> bool:
    return str(table or "").startswith(_AUTO_DATE_PREFIXES)


def light_for_pct(pct: float) -> str:
    if pct >= 80:
        return GREEN
    if pct >= 50:
        return AMBER
    return RED


def _ind(key: str, label: str, part: int, total: int, help_: str) -> Optional[dict]:
    if not total:
        return None
    pct = round(100.0 * part / total)
    return {"key": key, "label": label, "part": int(part), "total": int(total), "pct": pct,
            "light": light_for_pct(pct), "help": help_}


def build_indicators(result: Dict[str, Any]) -> List[dict]:
    ref = result.get("references") or {}
    out: List[Optional[dict]] = []

    cols = [c for c in ref.get("columns", []) or [] if not _auto(c.get("table"))]
    out.append(_ind("columns_used", "Columnas en uso", sum(1 for c in cols if c.get("status") != "UNUSED"),
                    len(cols), "Columnas usadas por un visual, una medida, una relación u otra parte del modelo. "
                               "Las que no se usan ocupan memoria sin aportar nada."))

    mref = [m for m in ref.get("measures", []) or [] if not _auto(m.get("table"))]
    out.append(_ind("measures_used", "Medidas en uso", sum(1 for m in mref if m.get("status") != "UNUSED"),
                    len(mref), "Medidas que aparecen en el informe o que usan otras medidas."))

    measures = [m for m in result.get("measures", []) or [] if not _auto(m.get("table"))]
    out.append(_ind("measures_formatted", "Medidas con formato de número",
                    sum(1 for m in measures if m.get("has_format") or m.get("has_dynamic_format_string")),
                    len(measures), "Con un formato definido (%, moneda, decimales) todos los visuales muestran "
                                   "la cifra igual."))
    out.append(_ind("measures_described", "Medidas con descripción",
                    sum(1 for m in measures if m.get("has_description") or m.get("description")),
                    len(measures), "La descripción aparece como ayuda emergente en la lista de campos y explica "
                                   "qué significa cada medida."))

    tables = [t for t in result.get("tables", []) or []
              if not (t.get("is_auto_date") or _auto(t.get("name")))
              and t.get("table_kind") not in _NO_RELATIONSHIP_KINDS and not t.get("is_parameter")
              and not t.get("is_calculation")]
    related = set()
    for r in result.get("relationships", []) or []:
        related.update([r.get("from_table"), r.get("to_table")])
    if len(tables) > 1:
        out.append(_ind("tables_connected", "Tablas conectadas al modelo",
                        sum(1 for t in tables if t.get("name") in related), len(tables),
                        "Tablas de datos con al menos una relación. Una tabla suelta no se filtra con el "
                        "resto y puede dar cifras incorrectas."))

    summ = (result.get("lineage") or {}).get("summary", {}) or {}
    with_src = int(summ.get("tables_with_source", 0) or 0)
    kinds = {t.get("name"): t.get("table_kind") for t in result.get("tables", []) or []}
    # calculated / entered tables have no external source by design: they do not count as missing
    without = [t for t in summ.get("tables_without_source", []) or []
               if not _auto(t) and kinds.get(t, "MODEL_TABLE") == "MODEL_TABLE"]
    out.append(_ind("tables_with_source", "Tablas con origen identificado", with_src, with_src + len(without),
                    "Tablas para las que se sabe de qué sistema y objeto vienen los datos."))

    rsum = ref.get("summary", {}) or {}
    ok_fields = sum((rsum.get("report_consumers_by_type") or {}).values())
    broken = int(rsum.get("broken_report_fields", 0) or 0)
    if result.get("pages"):
        out.append(_ind("report_fields_ok", "Campos del informe que funcionan", ok_fields, ok_fields + broken,
                        "Campos de visuales, filtros y marcadores que apuntan a algo que existe en el modelo."))

    return [i for i in out if i]


def indicator(indicators: List[dict], key: str) -> Optional[dict]:
    return next((i for i in indicators if i["key"] == key), None)
