#!/usr/bin/env python3
"""
Resumen ejecutivo de una página en Markdown: nota, estado por área e indicadores clave.

Pura lógica, sin Streamlit. No incluye recomendaciones: el detalle está en la
documentación técnica y extendida.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, Optional

from .indicators import build_indicators

GREEN, AMBER, RED, GREY = "green", "amber", "red", "grey"
LIGHT_TEXT = {GREEN: "Verde", AMBER: "Ámbar", RED: "Rojo", GREY: "Sin dato"}
LIGHT_EMOJI = {GREEN: "\U0001f7e2", AMBER: "\U0001f7e1", RED: "\U0001f534", GREY: "\u26aa"}
VERDICT = {
    GREEN: "En buen estado",
    AMBER: "Necesita atención",
    RED: "Necesita bastante trabajo",
    GREY: "Puntuación no disponible",
}

# Áreas con puntuación propia en el scoring (clave de la dimensión)
AREAS = [
    ("Modelo", "model_health"),
    ("Cálculos (DAX)", "dax_quality"),
    ("Informe", "report_design"),
    ("Gobierno", "governance"),
]


def light_for_score(score: Optional[float]) -> str:
    if score is None:
        return GREY
    if score >= 75:
        return GREEN
    if score >= 60:
        return AMBER
    return RED


def build_markdown(result: Dict[str, Any]) -> str:
    sr = result.get("scoring_result")
    score = getattr(sr, "global_score", None)
    grade = getattr(sr, "grade", None)
    dimensions = getattr(sr, "dimensions", None) or {}
    light = light_for_score(score)

    tables = [t for t in result.get("tables", []) or [] if not t.get("is_auto_date")]
    measures = result.get("measures", []) or []
    pages = result.get("pages", []) or []
    project = result.get("project_name", "Proyecto")

    score_txt = f"{score}/100" if score is not None else "sin puntuación"
    grade_txt = f" (nota {grade})" if grade else ""
    out = [
        f"# Resumen ejecutivo — {project}",
        "",
        f"*{date.today().strftime('%d/%m/%Y')} · {len(tables)} tablas · {len(measures)} medidas · "
        f"{len(pages)} páginas*",
        "",
        f"## {LIGHT_EMOJI[light]} {VERDICT[light]}: {score_txt}{grade_txt}",
        "",
    ]

    if sr is not None:
        out += [
            f"Hallazgos de calidad: {sr.critical_count} críticos · {sr.warning_count} avisos · "
            f"{sr.info_count} informativos.",
            "",
            "## Estado por área",
            "",
            "| Área | Estado | Puntuación |",
            "| --- | --- | --- |",
        ]
        for label, key in AREAS:
            dim = dimensions.get(key)
            dim_score = getattr(dim, "score", None)
            dim_light = light_for_score(dim_score)
            sc = f"{dim_score}/100" if dim_score is not None else "—"
            out.append(f"| {label} | {LIGHT_EMOJI[dim_light]} {LIGHT_TEXT[dim_light]} | {sc} |")

    indicators = build_indicators(result)
    if indicators:
        out += ["", "## Indicadores clave", ""]
        for i in indicators:
            out.append(f"- {LIGHT_EMOJI[i['light']]} **{i['label']}:** {i['pct']} % ({i['part']} de {i['total']})")

    out += ["", "---", "*Generado por el analizador de proyectos Power BI. Análisis estático de los archivos del "
            "proyecto: no se leen datos.*", ""]
    return "\n".join(out)
