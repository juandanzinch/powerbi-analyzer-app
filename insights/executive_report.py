#!/usr/bin/env python3
"""
Resumen ejecutivo de una página para responsables (Markdown y PDF).

Reutiliza el resumen de la portada (semáforo, áreas, 5 prioridades) y los
indicadores clave. Sin códigos técnicos: el detalle para el equipo de
desarrollo va en el paquete ZIP técnico.

El PDF se dibuja con matplotlib (ya es una dependencia), sin librerías nuevas.
build_figure() devuelve la figura (útil para pruebas); build_pdf() la guarda como PDF.
"""

from __future__ import annotations

import io
import textwrap
from datetime import date
from typing import Any, Dict, List, Optional

from .actions import build_actions, build_executive_summary
from .indicators import build_indicators
from . import catalog as C

LIGHT_TEXT = {"green": "Verde", "amber": "Ámbar", "red": "Rojo", "grey": "Sin dato"}
LIGHT_EMOJI = {"green": "\U0001f7e2", "amber": "\U0001f7e1", "red": "\U0001f534", "grey": "\u26aa"}
LIGHT_HEX = {"green": "#16a34a", "amber": "#d97706", "red": "#dc2626", "grey": "#9ca3af"}
_SEV_HEX = {C.HIGH: "#dc2626", C.MEDIUM: "#ea580c", C.LOW: "#2563eb"}


def _data(result: Dict[str, Any], actions: Optional[List[dict]] = None) -> Dict[str, Any]:
    actions = build_actions(result) if actions is None else actions
    s = build_executive_summary(result, actions)
    quick = [a for a in actions if a["effort"] == C.QUICK]
    return {
        "project": result.get("project_name", "Proyecto"),
        "date": date.today().strftime("%d/%m/%Y"),
        "summary": s,
        "indicators": build_indicators(result),
        "actions": actions,
        "quick": quick,
        "counts": {
            "tables": len([t for t in result.get("tables", []) or [] if not t.get("is_auto_date")]),
            "measures": len(result.get("measures", []) or []),
            "pages": len(result.get("pages", []) or []),
        },
    }


def _next_steps(d: Dict[str, Any]) -> List[str]:
    s, quick = d["summary"], d["quick"]
    steps = []
    high = s["totals"].get(C.HIGH, 0)
    if high:
        steps.append(f"Resolver primero {'el punto' if high == 1 else f'los {high} puntos'} de prioridad alta.")
    if quick:
        steps.append(f"Aprovechar {'el arreglo rápido' if len(quick) == 1 else f'los {len(quick)} arreglos rápidos'}: "
                     "suelen llevar pocos minutos cada uno.")
    steps.append("Pasar el paquete técnico (ZIP) al equipo de desarrollo: contiene el detalle de cada hallazgo.")
    steps.append("Repetir el análisis después de los cambios para comprobar la mejora.")
    return steps


# ============================================================================
# Markdown
# ============================================================================

def build_markdown(result: Dict[str, Any], actions: Optional[List[dict]] = None) -> str:
    d = _data(result, actions)
    s = d["summary"]
    score = f"{s['score']}/100" if s["score"] is not None else "sin puntuación"
    grade = f" (nota {s['grade']})" if s["grade"] else ""
    c = d["counts"]
    out = [
        f"# Resumen ejecutivo — {d['project']}",
        "",
        f"*{d['date']} · {c['tables']} tablas · {c['measures']} medidas · {c['pages']} páginas*",
        "",
        f"## {LIGHT_EMOJI[s['light']]} {s['verdict']}: {score}{grade}",
        "",
        s["sentence"],
        "",
        "## Estado por área",
        "",
        "| Área | Estado | Puntuación | Acciones | Lo más importante |",
        "| --- | --- | --- | --- | --- |",
    ]
    for card in s["cards"]:
        sc = f"{card['score']}/100" if card["score"] is not None else "—"
        out.append(f"| {card['area']} | {LIGHT_EMOJI[card['light']]} {LIGHT_TEXT[card['light']]} | {sc} | "
                   f"{card['actions']} | {card['headline']} |")
    if d["indicators"]:
        out += ["", "## Indicadores clave", ""]
        for i in d["indicators"]:
            out.append(f"- {LIGHT_EMOJI[i['light']]} **{i['label']}:** {i['pct']} % ({i['part']} de {i['total']})")
    out += ["", "## Las 5 prioridades", ""]
    if not s["top_actions"]:
        out.append("No hay nada que arreglar.")
    for n, a in enumerate(s["top_actions"], 1):
        out.append(f"{n}. **{a['title']}** — {a['how']}  ")
        out.append(f"   *{a['area']} · prioridad {a['severity'].lower()} · {a['effort'].lower()}*")
    if s["strengths"]:
        out += ["", "## Lo que está bien", ""] + [f"- {x}" for x in s["strengths"]]
    out += ["", "## Próximos pasos", ""] + [f"- {x}" for x in _next_steps(d)]
    out += ["", "---", "*Generado por el Analizador de proyectos Power BI. Análisis estático de los archivos del "
            "proyecto: no se leen datos.*", ""]
    return "\n".join(out)


# ============================================================================
# PDF (una página A4)
# ============================================================================

def build_pdf(result: Dict[str, Any], actions: Optional[List[dict]] = None) -> bytes:
    """One A4 page as PDF bytes."""
    buf = io.BytesIO()
    build_figure(result, actions).savefig(buf, format="pdf")
    return buf.getvalue()


def build_figure(result: Dict[str, Any], actions: Optional[List[dict]] = None):
    """Draw the one-page summary on a matplotlib Figure (A4 portrait)."""
    from matplotlib.backends.backend_pdf import FigureCanvasPdf
    from matplotlib.figure import Figure
    from matplotlib.patches import Ellipse, FancyBboxPatch, Rectangle

    d = _data(result, actions)
    s = d["summary"]
    W, H = 8.27, 11.69  # A4 in inches
    fig = Figure(figsize=(W, H))
    FigureCanvasPdf(fig)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    ratio = W / H
    dark, grey = "#111827", "#6b7280"
    L, R = 0.06, 0.94
    BOTTOM = 0.07

    def text(x, y, txt, size=9, color=dark, weight="normal", **kw):
        ax.text(x, y, txt, fontsize=size, color=color, fontweight=weight, va="top", **kw)

    def wrap(txt, width, lines=2):
        parts = textwrap.wrap(str(txt), width) or [""]
        if len(parts) > lines:
            parts = parts[:lines]
            parts[-1] = parts[-1].rstrip(" .,;:") + "…"
        return parts

    # -- cabecera ---------------------------------------------------------------
    ax.add_patch(Rectangle((0, 0.93), 1, 0.07, color="#1f2937"))
    text(L, 0.985, "Resumen ejecutivo", size=18, color="white", weight="bold")
    c = d["counts"]
    text(L, 0.952, f"{d['project']}  ·  {d['date']}  ·  {c['tables']} tablas, {c['measures']} medidas, "
                   f"{c['pages']} páginas", size=9.5, color="#e5e7eb")

    # -- puntuación + veredicto ---------------------------------------------------
    y = 0.905
    col = LIGHT_HEX[s["light"]]
    cx, cy, rad = 0.14, y - 0.06, 0.075
    ax.add_patch(Ellipse((cx, cy), rad * 2, rad * 2 * ratio, fill=False, lw=5, color=col))
    ax.text(cx, cy + 0.006, "—" if s["score"] is None else str(s["score"]), fontsize=26, fontweight="bold",
            color=col, ha="center", va="center")
    ax.text(cx, cy - 0.028, f"de 100 · nota {s['grade']}" if s["grade"] else "de 100", fontsize=8,
            color=grey, ha="center", va="center")
    text(0.26, y - 0.012, s["verdict"], size=17, color=col, weight="bold")
    yy = y - 0.045
    for line in wrap(s["sentence"], 70, 3):
        text(0.26, yy, line, size=10.5)
        yy -= 0.018
    t = s["totals"]
    text(0.26, yy - 0.006, f"Prioridad alta: {t.get(C.HIGH, 0)}   ·   Media: {t.get(C.MEDIUM, 0)}   ·   "
                           f"Baja: {t.get(C.LOW, 0)}   ·   Arreglos rápidos: {t['quick_wins']}", size=9, color=grey)
    y = cy - rad * ratio - 0.03

    # -- áreas -------------------------------------------------------------------------
    text(L, y, "Estado por área", size=12, weight="bold")
    y -= 0.026
    for card in s["cards"]:
        lc = LIGHT_HEX[card["light"]]
        ax.add_patch(Ellipse((L + 0.008, y - 0.006), 0.014, 0.014 * ratio, color=lc))
        text(L + 0.025, y, card["area"], size=9.5, weight="bold")
        sc = f"{card['score']}/100" if card["score"] is not None else "—"
        text(0.33, y, sc, size=9.5, color=lc, weight="bold")
        text(0.42, y, f"{card['actions']} acc.", size=9, color=grey)
        text(0.51, y, wrap(card["headline"], 54, 1)[0], size=8.5, color=dark)
        y -= 0.022
    y -= 0.008

    # -- indicadores (barras) -------------------------------------------------------
    inds = d["indicators"]
    if inds:
        text(L, y, "Indicadores clave", size=12, weight="bold")
        y -= 0.026
        colw = (R - L) / 2
        for i, ind in enumerate(inds):
            x0 = L + (i % 2) * colw
            if i and i % 2 == 0:
                y -= 0.036
            lc = LIGHT_HEX[ind["light"]]
            text(x0, y, f"{ind['label']}", size=8.5)
            text(x0 + colw - 0.03, y, f"{ind['pct']} %", size=8.5, weight="bold", color=lc, ha="right")
            bw = colw - 0.04
            ax.add_patch(FancyBboxPatch((x0, y - 0.024), bw, 0.006, boxstyle="round,pad=0,rounding_size=0.003",
                                        color="#e5e7eb", lw=0))
            if ind["pct"]:
                ax.add_patch(FancyBboxPatch((x0, y - 0.024), bw * ind["pct"] / 100.0, 0.006,
                                            boxstyle="round,pad=0,rounding_size=0.003", color=lc, lw=0))
        y -= 0.05

    # -- 5 prioridades ----------------------------------------------------------------
    text(L, y, "Las 5 prioridades", size=12, weight="bold")
    y -= 0.026
    if not s["top_actions"]:
        text(L, y, "No hay nada que arreglar.", size=10)
        y -= 0.02
    for n, a in enumerate(s["top_actions"], 1):
        if y < BOTTOM + 0.12:
            break
        sc = _SEV_HEX.get(a["severity"], grey)
        ax.add_patch(FancyBboxPatch((L, y - 0.017), 0.022, 0.016, boxstyle="round,pad=0.002", color=sc, lw=0))
        ax.text(L + 0.011, y - 0.009, str(n), fontsize=9, color="white", fontweight="bold", ha="center", va="center")
        yy = y
        for line in wrap(a["title"], 88, 2):
            text(L + 0.035, yy, line, size=9.5, weight="bold")
            yy -= 0.016
        for line in wrap("→ " + a["how"], 100, 2):
            text(L + 0.035, yy, line, size=8.5, color="#374151")
            yy -= 0.0145
        text(L + 0.035, yy, f"{a['area']} · prioridad {a['severity'].lower()} · {a['effort'].lower()}",
             size=7.5, color=grey, style="italic")
        y = yy - 0.022

    # -- lo que está bien + próximos pasos (dos columnas) -----------------------------
    if y > BOTTOM + 0.07:
        mid = 0.5
        text(L, y, "Lo que está bien", size=11, weight="bold")
        text(mid, y, "Próximos pasos", size=11, weight="bold")
        y0 = y - 0.022
        yl = y0
        for x in (s["strengths"] or ["Sin puntos destacados en esta revisión."])[:3]:
            for k, line in enumerate(wrap(x, 50, 2)):
                text(L, yl, ("✓ " if k == 0 else "   ") + line, size=8.5, color="#166534")
                yl -= 0.0145
            yl -= 0.004
        yr = y0
        for x in _next_steps(d)[:4]:
            for k, line in enumerate(wrap(x, 52, 2)):
                if yr < BOTTOM:
                    break
                text(mid, yr, ("• " if k == 0 else "   ") + line, size=8.5)
                yr -= 0.0145
            yr -= 0.004

    # -- pie ----------------------------------------------------------------------------
    ax.plot([L, R], [0.045, 0.045], color="#e5e7eb", lw=1)
    text(L, 0.037, "Generado por el Analizador de proyectos Power BI · Análisis estático de los archivos del "
                   "proyecto (no se leen datos).", size=7, color=grey)
    text(L, 0.024, "El detalle técnico de cada hallazgo está en el paquete ZIP para el equipo de desarrollo.",
         size=7, color=grey)
    return fig
