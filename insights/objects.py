#!/usr/bin/env python3
"""
Question-oriented views over the pipeline result (no Streamlit here).

Reuses what the parsers already computed - references (who uses what, blast
radius), lineage (where data comes from) and the unified actions - to answer
the questions a report owner actually asks:

    build_index / search_objects   find a table, column or measure by name
    object_card                    one card per object: where it comes from,
                                   where it is used, what depends on it, problems
    build_cleanup                  what can I clean up or delete?
    sensitive_objects              what would break the most if I changed it?
    build_sources                  where does the data come from?
"""

from __future__ import annotations

import json
from collections import Counter, OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import catalog as C

TABLE, COLUMN, MEASURE = "Table", "Column", "Measure"
KIND_ICON = {TABLE: "\U0001f5c2\ufe0f", MEASURE: "\U0001f4d0", COLUMN: "\U0001f524"}
_KIND_ORDER = {TABLE: 0, MEASURE: 1, COLUMN: 2}
KIND_ES = {TABLE: "Tabla", COLUMN: "Columna", MEASURE: "Medida"}

# Usage status in plain language: (icon, short text)
STATUS_PLAIN = {
    "REPORT": ("\U0001f7e2", "Se usa en el informe"),
    "INDIRECT": ("\U0001f7e2", "Se usa en el informe a través de otras medidas"),
    "MODEL_ONLY": ("\U0001f7e1", "Solo se usa dentro del modelo, no aparece en este informe"),
    "UNUSED": ("\u26aa", "No se usa en ningún sitio"),
}

# Consumer types that live in the report vs. inside the model
REPORT_USES = {
    "visual_field": "Se muestra en el visual", "slicer": "Segmentación", "visual_filter": "Filtro del visual",
    "page_filter": "Filtro de página", "report_filter": "Filtro del informe (todas las páginas)",
    "tooltip_filter": "Filtro de página de información sobre herramientas",
    "drillthrough_filter": "Filtro de obtención de detalles",
    "conditional_formatting": "Formato condicional", "visual_sort": "Ordena el visual",
    "bookmark": "Marcador", "mobile_layout": "Diseño móvil", "visual_state": "Estado del visual",
}
MODEL_USES = {
    "measure": "La usa la medida", "calculated_column": "La usa la columna calculada",
    "calculated_table": "La usa la tabla calculada", "field_parameter": "Opción de un parámetro de campo",
    "calculation_item": "Elemento de un grupo de cálculo", "rls_filter": "Filtro de un rol de seguridad (RLS)",
    "dynamic_format_string": "Formato dinámico", "relationship": "Clave de una relación",
    "sort_by_column": "Ordena otra columna", "group_by": "Columna de agrupación",
    "hierarchy_level": "Nivel de una jerarquía",
}
IGNORED_USES = {"format_selector"}

VISUAL_NAMES = {
    "card": "Tarjeta", "cardVisual": "Tarjeta", "multiRowCard": "Tarjeta de varias filas", "kpi": "KPI",
    "barChart": "Gráfico de barras", "clusteredBarChart": "Gráfico de barras",
    "stackedBarChart": "Gráfico de barras apiladas", "columnChart": "Gráfico de columnas",
    "clusteredColumnChart": "Gráfico de columnas", "stackedColumnChart": "Gráfico de columnas apiladas",
    "lineChart": "Gráfico de líneas", "areaChart": "Gráfico de áreas",
    "lineClusteredColumnComboChart": "Gráfico de líneas y columnas", "pieChart": "Gráfico circular",
    "donutChart": "Gráfico de anillos", "tableEx": "Tabla", "pivotTable": "Matriz", "slicer": "Segmentación",
    "map": "Mapa", "filledMap": "Mapa coroplético", "gauge": "Medidor", "waterfallChart": "Gráfico de cascada",
    "scatterChart": "Gráfico de dispersión", "treemap": "Gráfico de rectángulos", "funnel": "Embudo",
    "textbox": "Cuadro de texto",
}

STORAGE_PLAIN = {
    "import": "Import (copia que se actualiza según programación)",
    "directquery": "DirectQuery (consulta el origen cada vez)",
    "dual": "Dual (Import o DirectQuery según convenga)",
    "directlake": "Direct Lake (lee los archivos del lago directamente)",
}

TABLE_KIND_PLAIN = {
    "MODEL_TABLE": "Se carga desde un origen de datos",
    "CALCULATED_TABLE": "Se calcula dentro del modelo (DAX)",
    "CALCULATION": "Tabla que solo contiene medidas",
    "CALCULATION_GROUP": "Grupo de cálculo",
    "FIELD_PARAMETER": "Parámetro de campo (permite cambiar de campo)",
    "PARAMETER": "Parámetro de hipótesis",
    "AUTO_DATE": "Tabla de fechas creada automáticamente por Power BI",
}

ROLE_PLAIN = {
    "FACT": "Tabla de hechos (transacciones / cifras)",
    "DIMENSION": "Tabla de dimensión (describe cosas: clientes, productos...)",
    "BRIDGE": "Tabla puente (une dos dimensiones)",
    "CALCULATION": "Tabla de cálculos / medidas",
    "PARAMETER": "Tabla de parámetros",
}

_AUTO_DATE_PREFIXES = ("LocalDateTable_", "DateTableTemplate_")
ALL_PAGES = "Todas las páginas"


def visual_name(label: str) -> str:
    return VISUAL_NAMES.get(label, label or "Visual")


def on_page(visual: str, page: str) -> str:
    return f"{visual} en «{page}»"


def storage_plain(mode: Optional[str]) -> str:
    if not mode:
        return "—"
    return STORAGE_PLAIN.get(str(mode).lower(), str(mode))


def _is_auto(table: str, t: Optional[dict] = None) -> bool:
    return bool(t and t.get("is_auto_date")) or str(table).startswith(_AUTO_DATE_PREFIXES)


# ============================================================================
# Lookups (cached on the result dict)
# ============================================================================

def _lookups(result: Dict[str, Any]) -> Dict[str, Any]:
    if "_lookups" in result:
        return result["_lookups"]
    ref = result.get("references") or {}
    tables = {t.get("name"): t for t in result.get("tables", []) or []}
    columns = {}
    for t in tables.values():
        for c in t.get("columns", []) or []:
            columns[(t.get("name"), c.get("name"))] = c
    lk = {
        "tables": tables,
        "columns": columns,
        "measures": {m.get("name"): m for m in result.get("measures", []) or []},
        "m_ref": {m.get("name"): m for m in ref.get("measures", []) or []},
        "c_ref": {(c.get("table"), c.get("column")): c for c in ref.get("columns", []) or []},
        "lin_tables": {t.get("table"): t for t in (result.get("lineage") or {}).get("tables", []) or []},
        "classes": _load_classifications(result),
        "graph": None,
    }
    try:
        from parsers.parse_lineage import lineage_graph
        if result.get("lineage"):
            lk["graph"] = lineage_graph(result["lineage"])
    except Exception:  # lineage is optional for the card
        lk["graph"] = None
    result["_lookups"] = lk
    return lk


def _load_classifications(result: Dict[str, Any]) -> Dict[str, dict]:
    data_dir = result.get("data_dir")
    if not data_dir:
        return {}
    path = Path(data_dir) / "classifications.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return {c.get("table_name"): c for c in data.get("table_classifications", []) or []}


# ============================================================================
# Search
# ============================================================================

def build_index(result: Dict[str, Any]) -> List[dict]:
    """Every table, column and measure the user can look up (auto date tables excluded)."""
    if "_index" in result:
        return result["_index"]
    lk = _lookups(result)
    out: List[dict] = []
    for name, t in lk["tables"].items():
        if _is_auto(name, t):
            continue
        out.append({"id": f"table::{name}", "kind": TABLE, "name": name, "table": name, "label": name})
        for c in t.get("columns", []) or []:
            cname = c.get("name")
            out.append({"id": f"column::{name}::{cname}", "kind": COLUMN, "name": cname, "table": name,
                        "label": f"{name}[{cname}]"})
    for name, m in lk["measures"].items():
        if _is_auto(m.get("table", "")):
            continue
        out.append({"id": f"measure::{name}", "kind": MEASURE, "name": name, "table": m.get("table", ""),
                    "label": f"[{name}]"})
    result["_index"] = out
    return out


def display_name(entry: dict) -> str:
    icon = KIND_ICON.get(entry["kind"], "")
    if entry["kind"] == TABLE:
        return f"{icon} {entry['name']}  ·  tabla"
    return f"{icon} {entry['name']}  ·  {KIND_ES.get(entry['kind'], entry['kind']).lower()} de {entry['table']}"


def search_objects(index: List[dict], text: str, limit: int = 50) -> List[dict]:
    q = (text or "").strip().lower()
    if not q:
        return []
    scored = []
    for e in index:
        name, label = e["name"].lower(), e["label"].lower()
        if name == q:
            rank = 0
        elif name.startswith(q):
            rank = 1
        elif q in name:
            rank = 2
        elif q in label or q in e["table"].lower():
            rank = 3
        else:
            continue
        scored.append((rank, _KIND_ORDER.get(e["kind"], 9), e["label"].lower(), e))
    scored.sort(key=lambda x: x[:3])
    return [s[3] for s in scored[:limit]]


# ============================================================================
# Object card
# ============================================================================

def _records_for(entry: dict, lk: Dict[str, Any]) -> List[Tuple[str, dict]]:
    """(label, reference record) for the object - or for every member when it is a table."""
    if entry["kind"] == MEASURE:
        rec = lk["m_ref"].get(entry["name"])
        return [(f"[{entry['name']}]", rec)] if rec else []
    if entry["kind"] == COLUMN:
        rec = lk["c_ref"].get((entry["table"], entry["name"]))
        return [(entry["label"], rec)] if rec else []
    t = entry["name"]
    recs = [(f"{t}[{c}]", r) for (tt, c), r in lk["c_ref"].items() if tt == t]
    recs += [(f"[{n}]", r) for n, r in lk["m_ref"].items() if r.get("table") == t]
    return recs


def _table_status(records: List[Tuple[str, dict]]) -> Optional[str]:
    statuses = {r.get("status") for _, r in records}
    for s in ("REPORT", "INDIRECT", "MODEL_ONLY", "UNUSED"):
        if s in statuses:
            return s
    return None


def _facts(entry: dict, lk: Dict[str, Any]) -> Tuple[List[Tuple[str, str]], str, str]:
    """(facts, description, expression)."""
    facts: List[Tuple[str, str]] = []
    if entry["kind"] == TABLE:
        t = lk["tables"].get(entry["name"], {}) or {}
        cls = lk["classes"].get(entry["name"], {}) or {}
        role = cls.get("classification")
        if role:
            how = "IA" if cls.get("classification_method") == "ai" else "reglas"
            facts.append(("Papel", f"{ROLE_PLAIN.get(role, role.title())} — detectado por {how}"))
        facts.append(("Qué es", TABLE_KIND_PLAIN.get(t.get("table_kind"), t.get("table_kind") or "—")))
        mode = (lk["lin_tables"].get(entry["name"], {}) or {}).get("storage_mode")
        if mode:
            facts.append(("Cómo se cargan los datos", storage_plain(mode)))
        facts.append(("Columnas", str(t.get("column_count", 0))))
        facts.append(("Medidas", str(t.get("measure_count", 0))))
        if t.get("is_hidden"):
            facts.append(("Visibilidad", "Oculta para quien crea informes"))
        return facts, t.get("description") or "", ""
    if entry["kind"] == COLUMN:
        c = lk["columns"].get((entry["table"], entry["name"]), {}) or {}
        facts.append(("Tabla", entry["table"]))
        facts.append(("Tipo de dato", str(c.get("dataType") or "—")))
        facts.append(("Tipo", "Columna calculada (DAX)" if c.get("is_calculated") else "Se carga desde el origen"))
        if c.get("sourceColumn") and c.get("sourceColumn") != entry["name"]:
            facts.append(("Columna de origen", str(c.get("sourceColumn"))))
        if c.get("is_hidden"):
            facts.append(("Visibilidad", "Oculta para quien crea informes"))
        return facts, c.get("description") or "", c.get("expression") or ""
    m = lk["measures"].get(entry["name"], {}) or {}
    facts.append(("Tabla", entry["table"]))
    facts.append(("Formato de número", m.get("format_string") or ("Dinámico" if m.get("has_dynamic_format_string") else "Sin definir")))
    if m.get("display_folder"):
        facts.append(("Carpeta", m["display_folder"]))
    if m.get("is_hidden"):
        facts.append(("Visibilidad", "Oculta para quien crea informes"))
    return facts, m.get("description") or "", m.get("expression") or ""


def _lineage(entry: dict, lk: Dict[str, Any]) -> Tuple[Dict[str, List[str]], Dict[str, List[str]], Optional[str]]:
    """(upstream by type, downstream by type, lineage node id)."""
    g = lk["graph"]
    node = entry["id"]
    if g is None or node not in g:
        return {}, {}, None
    import networkx as nx

    def group(nodes) -> Dict[str, List[str]]:
        out: Dict[str, List[str]] = OrderedDict()
        for n in nodes:
            d = g.nodes[n]
            label = d.get("label", n)
            if d.get("type") == "visual":
                label = on_page(visual_name(label), d.get("page_name", ""))
            out.setdefault(d.get("type", "other"), []).append(label)
        return {k: sorted(set(v)) for k, v in out.items()}

    up = group(nx.ancestors(g, node))
    down_nodes = nx.descendants(g, node)
    if entry["kind"] == TABLE:  # its own columns are not "dependents"
        own = f"column::{entry['name']}::"
        down_nodes = {n for n in down_nodes if not str(n).startswith(own)}
    down = group(down_nodes)
    return up, down, node


def _usage(records: List[Tuple[str, dict]], kind: str) -> Tuple["OrderedDict[str, List[dict]]", List[Tuple[str, str]]]:
    """(report uses grouped by page, model uses)."""
    pages: "OrderedDict[str, List[dict]]" = OrderedDict()
    model: List[Tuple[str, str]] = []
    for label, rec in records:
        for c in rec.get("consumers", []) or []:
            ctype = c.get("consumer_type", "")
            if ctype in IGNORED_USES:
                continue
            if ctype in REPORT_USES:
                page = c.get("page") or (ALL_PAGES if ctype == "report_filter" else "—")
                how = REPORT_USES[ctype] + (f" ({c['role']})" if c.get("role") else "")
                pages.setdefault(page, []).append({
                    "visual": visual_name(c.get("consumer", "")) if ctype != "bookmark" else c.get("consumer", ""),
                    "how": how,
                    "field": label if kind == TABLE else "",
                })
            else:
                what = MODEL_USES.get(ctype, ctype.replace("_", " ").capitalize())
                model.append((what, c.get("consumer", "") + (f"  ← {label}" if kind == TABLE else "")))
    model = list(OrderedDict.fromkeys(model))
    return pages, model


def _impact(entry: dict, records: List[Tuple[str, dict]], pages: Dict[str, list],
            down: Dict[str, List[str]]) -> Dict[str, int]:
    if entry["kind"] != TABLE and records:
        br = records[0][1].get("blast_radius") or {}
        return {k: int(br.get(k, 0) or 0) for k in ("visuals", "pages", "measures", "bookmarks", "report_filters")}
    visuals = len(down.get("visual", [])) or sum(len(v) for p, v in pages.items() if p not in ("—",))
    return {
        "visuals": visuals,
        "pages": len(down.get("page", [])) or len([p for p in pages if p not in ("—", ALL_PAGES)]),
        "measures": len(down.get("measure", [])),
        "bookmarks": sum(1 for v in pages.values() for x in v if x["how"].startswith(REPORT_USES["bookmark"])),
        "report_filters": len(pages.get(ALL_PAGES, [])),
    }


def impact_sentence(impact: Dict[str, int], model_uses: int) -> Tuple[str, str]:
    """(level, sentence) with level in safe | model | report."""
    v, p, m = impact.get("visuals", 0), impact.get("pages", 0), impact.get("measures", 0)
    def pl(n, one, many):
        return f"{n} {one if n == 1 else many}"
    if v or impact.get("report_filters") or impact.get("bookmarks"):
        extra = f" y a {pl(m, 'medida', 'medidas')}" if m else ""
        where = f" en {pl(p, 'página', 'páginas')}" if p else ""
        return "report", (f"Cambiarlo o borrarlo afecta a {pl(v, 'visual', 'visuales')}{where}{extra} "
                          "de este informe.")
    if m or model_uses:
        what = (f"{pl(m, 'medida depende', 'medidas dependen')} de él" if m
                else "otras partes del modelo dependen de él")
        return "model", f"No aparece directamente en este informe, pero {what}: revísalas antes de cambiarlo."
    return "safe", ("Nada en este modelo ni en este informe lo usa. Parece seguro cambiarlo o borrarlo "
                    "(comprueba otros informes conectados al mismo modelo).")


def _match_names(entry: dict) -> set:
    t, n = entry["table"], entry["name"]
    if entry["kind"] == MEASURE:
        return {n, f"[{n}]", f"{t}[{n}]"}
    if entry["kind"] == COLUMN:
        return {f"{t}[{n}]", f"'{t}'[{n}]"}
    return {t}


def problems_for(entry: dict, actions: List[dict]) -> List[dict]:
    names = _match_names(entry)
    t = entry["table"]
    out = []
    for a in actions:
        for o in a.get("objects", []):
            if o in names:
                out.append(a)
                break
            if entry["kind"] == TABLE and (o.startswith(f"{t}[") or o.startswith(f"'{t}'[")
                                           or t in [x.strip() for x in o.replace("←→", "|").replace("→", "|").split("|")]):
                out.append(a)
                break
    return out


def object_card(result: Dict[str, Any], entry: dict, actions: List[dict]) -> Dict[str, Any]:
    lk = _lookups(result)
    records = _records_for(entry, lk)
    status = records[0][1].get("status") if entry["kind"] != TABLE and records else _table_status(records)
    facts, description, expression = _facts(entry, lk)
    up, down, node = _lineage(entry, lk)
    pages, model_uses = _usage(records, entry["kind"])
    impact = _impact(entry, records, pages, down)
    level, sentence = impact_sentence(impact, len(model_uses))
    lt = lk["lin_tables"].get(entry["table"], {}) or {}
    direct = {on_page(v["visual"], p) for p, vs in pages.items() for v in vs}
    indirect = [v for v in down.get("visual", []) if v not in direct]
    return {
        "entry": entry,
        "status": status,
        "status_plain": STATUS_PLAIN.get(status),
        "facts": facts,
        "description": description,
        "expression": expression,
        "comes_from": {
            "systems": up.get("source_system", []) or lt.get("source_systems", []),
            "objects": up.get("source_object", []) or lt.get("source_objects", []),
            "queries": up.get("query", []),
            "parameters": up.get("parameter", []),
            "tables": [x for x in up.get("table", []) if x != entry["table"] or entry["kind"] != TABLE],
            "columns": up.get("column", []),
            "measures": up.get("measure", []),
        },
        "pages": pages,
        "indirect_visuals": indirect,
        "model_uses": model_uses,
        "depends_on_it": {
            "measures": [m for m in down.get("measure", []) if m != entry["label"]],
            "columns": down.get("column", []),
            "tables": down.get("table", []),
        },
        "impact": impact,
        "impact_level": level,
        "impact_sentence": sentence,
        "problems": problems_for(entry, actions),
        "lineage_node": node,
    }


# ============================================================================
# What would break the most?
# ============================================================================

def sensitive_objects(result: Dict[str, Any], top: int = 15) -> List[dict]:
    """Measures and columns whose change affects the most visuals / measures."""
    lk = _lookups(result)
    rows = []
    for name, r in lk["m_ref"].items():
        br = r.get("blast_radius") or {}
        rows.append((MEASURE, name, r.get("table", ""), f"measure::{name}", br, r.get("status")))
    for (t, c), r in lk["c_ref"].items():
        if _is_auto(t):
            continue
        br = r.get("blast_radius") or {}
        rows.append((COLUMN, c, t, f"column::{t}::{c}", br, r.get("status")))
    rows = [x for x in rows if (x[4].get("visuals") or x[4].get("measures"))]
    rows.sort(key=lambda x: (-(x[4].get("visuals") or 0), -(x[4].get("measures") or 0), x[1]))
    return [{"kind": k, "name": n, "table": t, "id": i, "visuals": br.get("visuals", 0),
             "pages": br.get("pages", 0), "measures": br.get("measures", 0), "status": s}
            for k, n, t, i, br, s in rows[:top]]


# ============================================================================
# What can I clean up?
# ============================================================================

def _section(key, title, why, how, rows) -> dict:
    return {"key": key, "title": title, "why": why, "how": how, "rows": rows, "count": len(rows)}


def build_cleanup(result: Dict[str, Any], actions: List[dict]) -> Dict[str, Any]:
    lk = _lookups(result)
    ref = result.get("references") or {}
    expensive = set()
    for a in actions:
        if "ST-COL-07" in a["technical"]["codes"]:
            expensive.update(a["objects"])
    sections = []

    um = [r for r in lk["m_ref"].values() if r.get("status") == "UNUSED"]
    sections.append(_section(
        "unused_measures", "Medidas que nadie usa", C.REFERENCES["UNUSED_MEASURES"]["why"],
        C.REFERENCES["UNUSED_MEASURES"]["how"],
        [{"Objeto": r["name"], "Tabla": r.get("table", ""), "Nota": "Oculta" if r.get("is_hidden") else ""}
         for r in sorted(um, key=lambda x: (x.get("table", ""), x["name"]))]))

    chain = [r for r in lk["m_ref"].values()
             if r.get("status") == "MODEL_ONLY" and r.get("only_used_by_unused_chain")]
    sections.append(_section(
        "unused_chain", "Medidas que solo usan medidas sin uso",
        "Parecen usadas, pero solo por medidas de la lista anterior. Cuando se borren esas, estas también "
        "quedarán sin uso.",
        "Bórralas junto con las medidas sin uso.",
        [{"Objeto": r["name"], "Tabla": r.get("table", ""),
          "Nota": "La usan: " + ", ".join(c.get("consumer", "") for c in r.get("consumers", []) or [])}
         for r in sorted(chain, key=lambda x: x["name"])]))

    uc = [r for (t, c), r in lk["c_ref"].items() if r.get("status") == "UNUSED" and not _is_auto(t)]
    rows = []
    for r in sorted(uc, key=lambda x: (x.get("table", ""), x.get("column", ""))):
        notes = []
        if f"{r['table']}[{r['column']}]" in expensive:
            notes.append("Probablemente cara en memoria (muchos valores distintos)")
        if r.get("column_kind") == "CALCULATED" or (lk["columns"].get((r["table"], r["column"])) or {}).get("is_calculated"):
            notes.append("Columna calculada")
        if r.get("is_hidden"):
            notes.append("Oculta")
        rows.append({"Objeto": r["column"], "Tabla": r["table"], "Nota": ", ".join(notes)})
    sections.append(_section("unused_columns", "Columnas que nadie usa", C.REFERENCES["UNUSED_COLUMNS"]["why"],
                             C.REFERENCES["UNUSED_COLUMNS"]["how"], rows))

    dup = ref.get("duplicates", {}) or {}
    rows = []
    for kind, groups in (("Lógica idéntica", dup.get("identical_groups", [])),
                         ("Misma lógica, valores distintos", dup.get("same_structure_groups", []))):
        for grp in groups or []:
            names = [m.get("name", "") for m in grp.get("measures", []) or []]
            rows.append({"Objeto": ", ".join(names), "Tabla": ", ".join(sorted({m.get("table", "") for m in grp.get("measures", []) or []})),
                         "Nota": kind})
    sections.append(_section("duplicates", "Medidas que repiten la misma lógica", C.REFERENCES["DUPLICATES"]["why"],
                             C.REFERENCES["DUPLICATES"]["how"], rows))

    auto = [n for n, t in lk["tables"].items() if _is_auto(n, t)]
    sections.append(_section(
        "auto_date", "Tablas de fechas creadas automáticamente por Power BI", C.STRUCTURE["ST-TBL-01"]["why"],
        C.STRUCTURE["ST-TBL-01"]["how"],
        [{"Objeto": n, "Tabla": n, "Nota": "Oculta, creada por la fecha/hora automática"} for n in sorted(auto)]))

    pq = [f for f in (result.get("power_query") or {}).get("findings", []) or [] if f.get("code") == "PQ005"]
    sections.append(_section("unused_queries", "Consultas de Power Query que nadie usa", C.POWER_QUERY["PQ005"]["why"],
                             C.POWER_QUERY["PQ005"]["how"],
                             [{"Objeto": f.get("query", ""), "Tabla": "", "Nota": f.get("detail", "")} for f in pq]))

    tidy = []
    for label in ("Inactive relationship without documented USERELATIONSHIP", "Hidden visual still consuming query budget"):
        entry = C.SCORING.get(label)
        for a in actions:
            if entry and a["why"] == entry["why"]:
                tidy.append((entry, a))
    for entry, a in tidy:
        sections.append(_section(a["id"], a["title"], a["why"], a["how"],
                                 [{"Objeto": o, "Tabla": "", "Nota": ""} for o in a["objects"]] or
                                 [{"Objeto": a["title"], "Tabla": "", "Nota": ""}]))

    sections = [s for s in sections if s["count"]]
    return {
        "sections": sections,
        "total": sum(s["count"] for s in sections),
        "caveat": ("Solo se analiza este informe. Otros informes, archivos de Excel o herramientas conectados "
                   "al mismo modelo semántico pueden seguir usando estos objetos: compruébalo antes de borrar."),
    }


# ============================================================================
# Where does the data come from?
# ============================================================================

def build_sources(result: Dict[str, Any]) -> Dict[str, Any]:
    lin = result.get("lineage") or {}
    lk = _lookups(result)
    systems: "OrderedDict[str, dict]" = OrderedDict()
    for s in lin.get("sources", []) or []:
        sysname = s.get("system") or s.get("source_type") or "Origen desconocido"
        g = systems.setdefault(sysname, {"system": sysname, "type": s.get("source_type") or "",
                                         "category": s.get("category") or "", "objects": [], "tables": set(),
                                         "used_in_report": False, "pages": set()})
        g["objects"].append(s.get("object") or "—")
        g["tables"].update(s.get("tables", []) or [])
        g["used_in_report"] |= bool(s.get("used_in_report"))
        g["pages"].update(s.get("pages", []) or [])
    sys_list = []
    for g in systems.values():
        g["tables"] = sorted(g["tables"])
        g["pages"] = sorted(g["pages"])
        sys_list.append(g)

    rows, internal = [], []
    for t in lin.get("tables", []) or []:
        name = t.get("table", "")
        if _is_auto(name, lk["tables"].get(name)):
            continue
        row = {
            "Tabla": name,
            "Viene de": ", ".join(t.get("source_objects", []) or []) or "—",
            "Sistema de origen": ", ".join(t.get("source_systems", []) or []) or "—",
            "Cómo se cargan los datos": storage_plain(t.get("storage_mode")),
            "Se construye a partir de": ", ".join(t.get("upstream_tables", []) or []),
            "Se usa en el informe": "Sí" if t.get("used_in_report") else "No",
            "Páginas": ", ".join(t.get("pages", []) or []),
        }
        if not t.get("source_objects") and not t.get("source_systems"):
            kind = (lk["tables"].get(name) or {}).get("table_kind")
            internal.append({"Tabla": name, "Qué es": TABLE_KIND_PLAIN.get(kind, kind or "—"),
                             "Se construye a partir de": row["Se construye a partir de"],
                             "Se usa en el informe": row["Se usa en el informe"]})
        else:
            rows.append(row)

    params = (result.get("power_query") or {}).get("parameters", []) or []
    modes = Counter(str(t.get("storage_mode") or "").lower() for t in lin.get("tables", []) or [] if t.get("storage_mode"))
    return {
        "systems": sys_list,
        "tables": rows,
        "internal": internal,
        "parameters": params,
        "modes": {storage_plain(k): v for k, v in modes.items()},
        "limitations": lin.get("limitations", []) or [],
    }
