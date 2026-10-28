#!/usr/bin/env python3
"""
Streamlit views for the question-oriented navigation and the object search.

All the logic lives in ``insights.objects`` (pure Python); this module only
renders it. ``app.py`` passes in what it already owns (the unified actions and
the lineage DOT renderer) so there is no circular import.
"""

from __future__ import annotations

import csv
import io
from typing import Callable, Dict, List, Optional

import streamlit as st

from insights import catalog as ic
from insights import objects as O
from insights.indicators import build_indicators, indicator
from views import ui

_MAX_LIST = 12
_MAX_DIAGRAM_NODES = 120
_STORAGE_TERMS = ("Import", "DirectQuery", "Dual", "Direct Lake")


# ============================================================================
# small helpers
# ============================================================================

def _bullets(items: List[str], max_items: int = _MAX_LIST, code: bool = True) -> str:
    shown = items[:max_items]
    fmt = (lambda x: f"- `{x}`") if code else (lambda x: f"- {x}")
    lines = [fmt(x) for x in shown]
    if len(items) > max_items:
        lines.append(f"- … y {len(items) - max_items} más")
    return "\n".join(lines)


def _csv(rows: List[dict]) -> bytes:
    if not rows:
        return b""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")


def _key(r: dict) -> str:
    return str(r.get("project_name", "p"))


# ============================================================================
# Object card (Paso 4)
# ============================================================================

def render_card(r: dict, entry: dict, actions: List[dict], dot: Optional[Callable] = None,
                key: str = "card") -> None:
    c = O.object_card(r, entry, actions)
    e = c["entry"]
    expert = ui.is_expert()

    # -- cabecera ---------------------------------------------------------------
    st.markdown(f"### {O.KIND_ICON.get(e['kind'], '')} {e['name']}")
    sub = "Tabla" if e["kind"] == O.TABLE else f"{O.KIND_ES.get(e['kind'], e['kind'])} de la tabla **{e['table']}**"
    status = f"  ·  {c['status_plain'][0]} {c['status_plain'][1]}" if c["status_plain"] else ""
    st.markdown(sub + status)
    if c["description"]:
        st.markdown(f"_{c['description']}_")
    if c["facts"]:
        st.caption("  ·  ".join(f"**{k}:** {v}" for k, v in c["facts"] if k != "Tabla"),
                   help=ui.term_help(*_STORAGE_TERMS, "Tabla de hechos", "Tabla de dimensión"))

    # -- aviso de impacto + cifras ------------------------------------------------
    {"report": st.warning, "model": st.info, "safe": st.success}[c["impact_level"]](
        ("💥 " if c["impact_level"] == "report" else "") + c["impact_sentence"])
    imp = c["impact"]
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Visuales afectados", imp["visuals"],
              help="Visuales que cambian o se rompen si cambias o borras este objeto, directamente o a "
                   "través de otras medidas.")
    m2.metric("Páginas afectadas", imp["pages"])
    m3.metric("Medidas que dependen de él", imp["measures"], help=ui.term_help("Medida"))
    m4.metric("Problemas encontrados", len(c["problems"]))

    # -- 4 bloques ------------------------------------------------------------------
    left, right = st.columns(2)
    with left, st.container(border=True):
        st.markdown("**⬅️ De dónde viene**", help=ui.term_help("Linaje"))
        cf = c["comes_from"]
        parts = [("Sistema de origen", cf["systems"]), ("Tabla o archivo de origen", cf["objects"]),
                 ("Consulta de Power Query", cf["queries"]), ("Parámetros", cf["parameters"]),
                 ("Se construye a partir de las tablas", cf["tables"]), ("Usa las columnas", cf["columns"]),
                 ("Usa las medidas", cf["measures"])]
        if not expert:  # en básico basta con el origen y lo que usa directamente
            parts = [p for p in parts if p[0] not in ("Parámetros",)]
        if not any(v for _, v in parts):
            st.caption("No se ha encontrado origen: se crea dentro del modelo o no se pudo leer el origen.")
        for label, items in parts:
            if items:
                st.markdown(f"*{label}*")
                ui.short_list(items)

    with right, st.container(border=True):
        st.markdown("**📊 Dónde se usa en el informe**")
        if not c["pages"] and not c["indirect_visuals"]:
            st.caption("No aparece en ninguna página, visual, filtro ni marcador de este informe.")
        for page, uses in c["pages"].items():
            st.markdown(f"📄 **{page}**")
            lines = []
            for u in uses:
                field = f" — `{u['field']}`" if u.get("field") else ""
                lines.append(f"{u['visual']}: {u['how'].lower()}{field}")
            ui.short_list(lines, code=False)
        if c["indirect_visuals"]:
            st.markdown("*También llega, a través de otras medidas, a*")
            ui.short_list(c["indirect_visuals"], code=False)

    left, right = st.columns(2)
    with left, st.container(border=True):
        st.markdown("**🔗 Qué depende de él dentro del modelo**")
        dep = c["depends_on_it"]
        shown = False
        for label, items in (("Medidas", dep["measures"]), ("Columnas calculadas", dep["columns"]),
                             ("Tablas", dep["tables"])):
            if items:
                shown = True
                st.markdown(f"*{label}*")
                ui.short_list(items)
        other = [f"{what}: `{who}`" for what, who in c["model_uses"]
                 if not what.startswith(O.MODEL_USES["measure"])]
        if other:
            shown = True
            st.markdown("*Otros usos*")
            ui.short_list(other, code=False)
        if not shown:
            st.caption("Nada más en el modelo depende de él.")

    with right, st.container(border=True):
        st.markdown("**⚠️ Problemas que tiene**")
        if not c["problems"]:
            st.caption("No se han encontrado problemas en este objeto.")
        limit = len(c["problems"]) if expert else 5
        for a in c["problems"][:limit]:
            st.markdown(f"{ic.SEVERITY_ICON.get(a['severity'], '')} **{a['title']}**  \n"
                        f"<span style='font-size:0.9em;color:#6b7280'>👉 {a['how']}</span>",
                        unsafe_allow_html=True)
        if len(c["problems"]) > limit:
            st.caption(f"… y {len(c['problems']) - limit} más en *Todas las recomendaciones*.")

    if not expert:
        return  # la fórmula y el diagrama son detalle técnico
    if c["expression"]:
        with st.expander("Fórmula (DAX)"):
            st.code(c["expression"], language=None)

    lk = O._lookups(r)
    if dot is not None and c["lineage_node"] and lk.get("graph") is not None:
        if st.toggle("Mostrar diagrama de linaje", key=f"card_dot_{key}_{e['id']}"):
            from parsers.parse_lineage import trace
            sub = trace(lk["graph"], c["lineage_node"], "both")
            if sub.number_of_nodes() > _MAX_DIAGRAM_NODES:
                st.caption(f"El diagrama tiene {sub.number_of_nodes()} nodos, demasiados para dibujarlo aquí. "
                           "Usa *Detalle técnico → Linaje* para filtrarlo.")
            else:
                st.graphviz_chart(dot(sub, c["lineage_node"]), width="stretch")


def render_search(r: dict, actions: List[dict], dot: Optional[Callable] = None) -> None:
    """Search box shown above the question tabs."""
    key = _key(r)
    index = O.build_index(r)
    by_id = {e["id"]: e for e in index}
    q = st.text_input(
        "🔎 Busca una tabla, columna o medida",
        placeholder="Escribe un nombre, por ejemplo Ventas",
        key=f"obj_q_{key}",
        help="Muestra en una sola ficha de dónde viene, dónde se usa, qué depende de él y qué problemas tiene.",
    )
    if not q.strip():
        return
    hits = O.search_objects(index, q)
    if not hits:
        st.info(f"Ninguna tabla, columna ni medida coincide con «{q}».")
        return
    if len(hits) == 1:
        sel = hits[0]["id"]
    else:
        sel = st.selectbox(f"{len(hits)} coincidencias — elige una", [h["id"] for h in hits],
                           format_func=lambda i: O.display_name(by_id[i]), key=f"obj_sel_{key}_{q.strip().lower()}")
    with st.container(border=True):
        render_card(r, by_id[sel], actions, dot, key="search")


# ============================================================================
# What can I clean up?
# ============================================================================

def tab_cleanup(r: dict, actions: List[dict]) -> None:
    key = _key(r)
    cl = O.build_cleanup(r, actions)
    st.caption("Objetos que puedes borrar o simplificar para que el modelo sea más pequeño, más rápido "
               "y más fácil de mantener.")
    inds = build_indicators(r)
    ui.kpi_grid([i for i in (indicator(inds, "columns_used"), indicator(inds, "measures_used")) if i])
    if not cl["sections"]:
        st.success("No hay nada que limpiar: todas las medidas, columnas y consultas se usan.")
        return

    st.markdown(f"#### {cl['total']} objeto{'s' if cl['total'] != 1 else ''} que podrías quitar o simplificar")
    cols = st.columns(min(len(cl["sections"]), 4))
    for col, s in zip(cols, cl["sections"][:4]):
        col.metric(s["title"], s["count"])
    st.info("ℹ️ " + cl["caveat"] + " Escribe cualquier nombre en el buscador de arriba para ver dónde se usa.")

    all_rows = []
    for i, s in enumerate(cl["sections"]):
        with st.expander(f"{s['title']} ({s['count']})", expanded=(i == 0)):
            c1, c2 = st.columns(2)
            c1.markdown(f"**Por qué**  \n{s['why']}")
            c2.markdown(f"**Cómo**  \n{s['how']}")
            ui.glossary_note(s["title"], s["why"], s["how"])
            ui.short_table(s["rows"], key=f"cl_{key}_{s['key']}", label="objetos")
        all_rows += [{"Qué": s["title"], **row} for row in s["rows"]]
    st.download_button("⬇️ Descargar la lista de limpieza (CSV)", data=_csv(all_rows),
                       file_name=f"{key}_limpieza.csv", mime="text/csv", key=f"cl_csv_{key}")


# ============================================================================
# What breaks if I change X?
# ============================================================================

def tab_impact(r: dict, actions: List[dict], dot: Optional[Callable] = None) -> None:
    key = _key(r)
    index = O.build_index(r)
    by_id = {e["id"]: e for e in index}
    st.caption("Elige una tabla, columna o medida para ver todo lo que cambiaría o se rompería si la "
               "renombras, la cambias o la borras.")
    ordered = sorted(index, key=lambda e: (O._KIND_ORDER.get(e["kind"], 9), e["label"].lower()))
    sel = st.selectbox("Objeto que quieres cambiar", [e["id"] for e in ordered], index=None,
                       format_func=lambda i: O.display_name(by_id[i]),
                       placeholder="Elige o escribe un nombre…", key=f"imp_sel_{key}")
    if sel:
        with st.container(border=True):
            render_card(r, by_id[sel], actions, dot, key="impact")
        return

    rows = O.sensitive_objects(r, top=50)
    st.markdown("#### Los objetos que más se romperían")
    if not rows:
        st.caption("Ninguna medida ni columna alimenta un visual o una medida: nada del informe depende del modelo.")
        return
    st.caption("Medidas y columnas que usan más visuales y medidas. Cámbialas con cuidado.")
    table = [{
        "Objeto": x["name"], "Tipo": O.KIND_ES.get(x["kind"], x["kind"]).lower(), "Tabla": x["table"],
        "Visuales afectados": x["visuals"], "Páginas afectadas": x["pages"],
        "Medidas que dependen de él": x["measures"],
        "Estado": " ".join(O.STATUS_PLAIN.get(x["status"], ("", ""))).strip(),
    } for x in rows]
    if table:
        top = table[0]
        st.markdown(f"💥 El más sensible es **{top['Objeto']}** ({top['Tipo']} de {top['Tabla']}): "
                    f"afecta a **{top['Visuales afectados']}** visuales y a **{top['Medidas que dependen de él']}** medidas.")
    ui.short_table(table, key=f"imp_top_{key}", n=10, label="objetos")


# ============================================================================
# Where does the data come from?
# ============================================================================

def tab_sources(r: dict, actions: List[dict]) -> None:
    key = _key(r)
    src = O.build_sources(r)
    if not src["systems"] and not src["tables"] and not src["internal"]:
        st.info("La información de orígenes de datos no está disponible para este proyecto.")
        return
    st.caption("De dónde saca sus datos cada tabla y cómo se cargan en Power BI.")

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Sistemas de origen", len(src["systems"]),
              help="Bases de datos, archivos o servicios de los que se leen datos.")
    m2.metric("Tablas o archivos de origen", sum(len(s["objects"]) for s in src["systems"]))
    m3.metric("Tablas cargadas desde un origen", len(src["tables"]))
    m4.metric("Tablas creadas dentro del modelo", len(src["internal"]),
              help="Tablas calculadas con DAX o introducidas a mano: no leen ningún origen externo.")
    ind = indicator(build_indicators(r), "tables_with_source")
    if ind:
        ui.kpi_bar(ind)
    if src["modes"]:
        st.markdown("**Cómo se cargan los datos:** " + "  ·  ".join(
            f"{k} — {v} tabla{'s' if v != 1 else ''}" for k, v in src["modes"].items()),
            help=ui.term_help(*_STORAGE_TERMS))

    if src["systems"]:
        st.markdown("#### Sistemas de origen")
        cols = st.columns(min(len(src["systems"]), 3))
        for i, s in enumerate(src["systems"]):
            with cols[i % len(cols)], st.container(border=True):
                st.markdown(f"🗄️ **{s['system']}**")
                if s["type"]:
                    st.caption(f"{s['type']}" + (f" · {s['category']}" if s["category"] else ""))
                st.markdown(f"Alimenta **{len(s['tables'])}** tabla{'s' if len(s['tables']) != 1 else ''}: "
                            + ", ".join(f"`{t}`" for t in s["tables"][:8])
                            + (" …" if len(s["tables"]) > 8 else ""))
                if s["pages"]:
                    st.caption("Se ve en las páginas: " + ", ".join(s["pages"][:6])
                               + (" …" if len(s["pages"]) > 6 else ""))
                elif not s["used_in_report"]:
                    st.caption("No se ve en ninguna página de este informe.")

    if src["tables"]:
        st.markdown("#### Tabla por tabla")
        rows = ui.basic_columns(src["tables"], ["Se construye a partir de"])
        ui.short_table(rows, key=f"src_tables_{key}", label="tablas")
    if src["internal"]:
        st.markdown("#### Tablas creadas dentro del modelo")
        st.caption("No leen ningún origen externo: se calculan con DAX o se escriben a mano.")
        ui.short_table(src["internal"], key=f"src_int_{key}", label="tablas")
    if src["parameters"] and ui.is_expert():
        with st.expander(f"Parámetros ({len(src['parameters'])})"):
            st.dataframe([{k: v for k, v in p.items() if not isinstance(v, (list, dict))} for p in src["parameters"]],
                         width="stretch", hide_index=True)

    src_actions = [a for a in actions if a["area"] == ic.SOURCES]
    if src_actions:
        st.markdown(f"#### Qué mejorar en la carga de datos ({len(src_actions)})")
        limit = len(src_actions) if ui.is_expert() else 5
        for a in src_actions[:limit]:
            st.markdown(f"{ic.SEVERITY_ICON.get(a['severity'], '')} **{a['title']}**  \n👉 {a['how']}")
            ui.glossary_note(a["title"], a["why"], a["how"])
        if len(src_actions) > limit:
            st.caption(f"… y {len(src_actions) - limit} más en *Todas las recomendaciones*.")
    if ui.is_expert():
        st.caption("Diagrama de linaje completo y filtrable: *Detalle técnico → Linaje*.")
        if src["limitations"]:
            with st.expander("Qué no puede ver este análisis"):
                st.markdown(_bullets(src["limitations"], max_items=20, code=False))
