#!/usr/bin/env python3
"""
Unified, plain-language list of recommended actions + executive summary.

The pipeline produces findings in many technical formats (scoring issues,
DAX anti-patterns, structural rules, Power Query and storage findings,
usage analysis...).  ``build_actions`` merges them all into ONE format:

    {
      "id":        stable key (source:code),
      "area":      one of catalog.AREAS,
      "severity":  one of catalog.SEVERITIES (Alta | Media | Baja),
      "effort":    catalog.QUICK | MODERATE | LARGER,
      "title":     what is happening (plain language, with the count),
      "why":       why it matters,
      "how":       how to fix it,
      "objects":   affected objects (list of str),
      "count":     number of affected objects,
      "technical": {"codes": [...], "source": "...", "details": [...]}  # for experts
    }

``build_executive_summary`` turns the score and the actions into the data
shown on the Overview page (traffic light, area cards, top 5 actions).

Pure Python: no Streamlit import, so it can be unit-tested and reused by the CLI.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any, Dict, Iterable, List, Optional

from . import catalog as C

_AUTO_DATE_PREFIXES = ("LocalDateTable_", "DateTableTemplate_")
MAX_OBJECTS = 500


# ============================================================================
# helpers
# ============================================================================

def _get(obj: Any, key: str, default=None):
    """Read a field from a dict or an object (dataclass) alike."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _is_auto_date(table: str) -> bool:
    return bool(table) and table.startswith(_AUTO_DATE_PREFIXES)


def _obj(table: Optional[str], name: Optional[str]) -> str:
    table, name = (table or "").strip(), (name or "").strip()
    if table and name and name != table:
        return f"{table}[{name}]"
    return name or table or "—"


def _unique(items: Iterable[str]) -> List[str]:
    return list(OrderedDict.fromkeys(i for i in items if i))


class _Collector:
    """Groups raw findings by (source, code) and renders them as actions."""

    def __init__(self) -> None:
        self._groups: "OrderedDict[str, dict]" = OrderedDict()

    def add(self, source: str, code: str, entry: Optional[dict], objects: Iterable[str],
            details: Iterable[str] = (), fallback: Optional[dict] = None,
            count: Optional[int] = None) -> None:
        key = f"{source}:{code}"
        g = self._groups.setdefault(key, {
            "source": source, "code": code, "entry": entry, "fallback": fallback or {},
            "objects": [], "details": [], "count": 0,
        })
        g["objects"].extend(objects)
        g["details"].extend(d for d in details if d)
        if count is not None:
            g["count"] = max(g["count"], count)

    def actions(self) -> List[dict]:
        out = []
        for key, g in self._groups.items():
            objects = _unique(g["objects"])
            n = g["count"] or len(objects) or 1
            entry = g["entry"]
            fb = g["fallback"]
            if entry:
                action = {
                    "area": entry["area"], "severity": entry["severity"], "effort": entry["effort"],
                    "title": C.title_for(entry, n), "why": entry["why"], "how": entry["how"],
                }
            else:  # unknown code: keep the parser's wording, mapped to plain levels
                action = {
                    "area": fb.get("area", C.MODEL),
                    "severity": C.TECH_SEVERITY.get(str(fb.get("severity", "")).upper(), C.LOW),
                    "effort": C.MODERATE,
                    "title": f"{fb.get('name') or g['code']} ({n})" if n > 1 else (fb.get("name") or g["code"]),
                    "why": fb.get("why") or "",
                    "how": fb.get("fix") or "",
                }
            action.update({
                "id": key,
                "objects": objects[:MAX_OBJECTS],
                "count": n,
                "technical": {"codes": [g["code"]], "source": g["source"],
                              "details": _unique(g["details"])[:MAX_OBJECTS]},
            })
            out.append(action)
        return out


# ============================================================================
# collectors per source
# ============================================================================

def _from_references(ref: dict, col: _Collector) -> None:
    if not ref:
        return
    unused_m = [m for m in ref.get("measures", []) or [] if m.get("status") == "UNUSED"]
    if unused_m:
        col.add("Usage", "UNUSED_MEASURES", C.REFERENCES["UNUSED_MEASURES"],
                (_obj(m.get("table"), m.get("name")) for m in unused_m))

    unused_c = [c for c in ref.get("columns", []) or []
                if c.get("status") == "UNUSED" and not _is_auto_date(c.get("table", ""))]
    if unused_c:
        col.add("Usage", "UNUSED_COLUMNS", C.REFERENCES["UNUSED_COLUMNS"],
                (_obj(c.get("table"), c.get("column")) for c in unused_c))

    broken = (ref.get("report", {}) or {}).get("broken_references", []) or []
    if broken:
        col.add("Usage", "BROKEN_FIELDS", C.REFERENCES["BROKEN_FIELDS"],
                (_obj(b.get("table"), b.get("name")) for b in broken),
                (f"{_obj(b.get('table'), b.get('name'))} — pages: {', '.join(b.get('pages', []) or []) or '—'}"
                 for b in broken))

    cycles = (ref.get("graph_metrics", {}) or {}).get("cycles", []) or []
    if cycles:
        col.add("Usage", "CYCLES", C.REFERENCES["CYCLES"],
                (name for c in cycles for name in c),
                (" > ".join(c) for c in cycles), count=len(cycles))

    dup = ref.get("duplicates", {}) or {}
    groups = (dup.get("identical_groups", []) or []) + (dup.get("same_structure_groups", []) or [])
    if groups:
        col.add("Usage", "DUPLICATES", C.REFERENCES["DUPLICATES"],
                (m.get("name", "") for grp in groups for m in grp.get("measures", []) or []),
                (", ".join(m.get("name", "") for m in grp.get("measures", []) or []) for grp in groups),
                count=len(groups))

    ap = ref.get("antipatterns", {}) or {}
    catalog = ap.get("catalog", {}) or {}
    for item in ap.get("items", []) or []:
        code = item.get("code", "")
        spec = catalog.get(code, {}) or {}
        col.add("DAX analysis", code, C.DAX_PATTERNS.get(code),
                [_obj(item.get("table"), item.get("object"))],
                ["; ".join(item.get("details", []) or [])],
                fallback={"area": C.DAX, "name": spec.get("name") or item.get("name"),
                          "severity": spec.get("severity") or item.get("severity"), "fix": spec.get("fix")})

    for cc in ref.get("calculated_column_review", []) or []:
        code = cc.get("code", "")
        col.add("DAX analysis", code, C.DAX_PATTERNS.get(code),
                [_obj(cc.get("table"), cc.get("column"))], [cc.get("finding", "")],
                fallback={"area": C.MODEL, "name": cc.get("finding"), "severity": cc.get("severity")})


def _from_structure(ms: dict, col: _Collector) -> None:
    for f in (ms or {}).get("structural_findings", []) or []:
        code = f.get("rule_id", "")
        col.add("Model structure", code, C.STRUCTURE.get(code),
                [_obj(f.get("table"), f.get("object"))], [f.get("message", "")],
                fallback={"area": C.MODEL, "name": f.get("message"), "severity": f.get("severity"),
                          "fix": f.get("recommendation")})


def _from_power_query(pq: dict, col: _Collector) -> None:
    catalog = (pq or {}).get("finding_catalog", {}) or {}
    for f in (pq or {}).get("findings", []) or []:
        code = f.get("code", "")
        col.add("Power Query", code, C.POWER_QUERY.get(code),
                [f.get("query", "")],
                [f"{f.get('query', '')}: {f.get('detail', '')}"],
                fallback={"area": C.SOURCES, "name": f.get("name"), "severity": f.get("severity"),
                          "fix": (catalog.get(code, {}) or {}).get("fix")})


def _from_storage(stg: dict, col: _Collector) -> None:
    for f in (stg or {}).get("findings", []) or []:
        code = f.get("code", "")
        col.add("Storage", code, C.STORAGE.get(code),
                [f.get("table", "")], [f.get("detail", "")],
                fallback={"area": C.SOURCES, "name": f.get("name"), "severity": f.get("severity"),
                          "fix": f.get("fix")})


# Scoring issues already covered by a more detailed parser finding
_SCORING_COVERED_BY = {
    "String-typed relationship key (should be integer surrogate)": "Model structure:ST-COL-01",
    "Measure without explicit format string": "DAX analysis:DAX009",
    "FILTER() over full table (use column filter instead)": "DAX analysis:DAX001",
    "Nested iterator functions (SUMX inside SUMX)": "DAX analysis:DAX002",
    "Complex measure without VAR (risk of double evaluation)": "DAX analysis:DAX003",
    "Duplicate measure logic (consolidate into base measure)": "Usage:DUPLICATES",
}


_DIM_AREA = {"MOD": C.MODEL, "DAX": C.DAX, "REP": C.REPORT, "GOV": C.GOVERNANCE}


def _from_scoring(sr: Any, col: _Collector) -> None:
    issues = _get(sr, "issues", []) or []
    existing = set(col._groups)
    for issue in issues:
        label = _get(issue, "message", "") or ""
        if _SCORING_COVERED_BY.get(label) in existing:
            continue  # a more detailed parser finding already explains it
        dim = (_get(issue, "dimension", "") or "").upper()
        affected = _get(issue, "affected", []) or []
        area = _DIM_AREA.get(dim[:3], C.MODEL)
        col.add("Score", _get(issue, "code", "") or label, C.SCORING.get(label),
                affected, [], count=len(affected) or None,
                fallback={"area": area, "name": label, "severity": _get(issue, "severity", ""),
                          "fix": _get(issue, "recommendation", "")})


# ============================================================================
# public API
# ============================================================================

def sort_key(a: dict):
    """Most important first: severity, then quick wins, then most objects."""
    return (-C.SEVERITY_RANK.get(a["severity"], 0), C.EFFORT_RANK.get(a["effort"], 9), -a["count"], a["title"])


def build_actions(result: Dict[str, Any]) -> List[dict]:
    """Merge every finding of a pipeline result into one plain-language list."""
    col = _Collector()
    ref = result.get("references") or {}
    _from_references(ref, col)
    _from_structure(result.get("model_structure") or {}, col)
    _from_power_query(result.get("power_query") or {}, col)
    _from_storage(result.get("storage") or {}, col)
    _from_scoring(result.get("scoring_result"), col)
    return sorted(col.actions(), key=sort_key)


# ---- executive summary -----------------------------------------------------

GREEN, AMBER, RED, GREY = "green", "amber", "red", "grey"
LIGHT_ICON = {GREEN: "\U0001f7e2", AMBER: "\U0001f7e1", RED: "\U0001f534", GREY: "\u26aa"}
VERDICT = {
    GREEN: "En buen estado",
    AMBER: "Necesita atención",
    RED: "Necesita bastante trabajo",
    GREY: "Puntuación no disponible",
}

# Overview cards: (area, scoring dimension key or None, short description)
CARDS = [
    (C.MODEL, "model_health", "Tablas, relaciones y columnas"),
    (C.DAX, "dax_quality", "Cómo están escritos los cálculos"),
    (C.REPORT, "report_design", "Páginas, visuales y campos rotos"),
    (C.SOURCES, None, "Power Query, actualización y almacenamiento"),
    (C.GOVERNANCE, "governance", "Roles de seguridad, nombres, documentación"),
]


def light_for_score(score: Optional[float]) -> str:
    if score is None:
        return GREY
    if score >= 75:
        return GREEN
    if score >= 60:
        return AMBER
    return RED


def _light_for_actions(actions: List[dict]) -> str:
    sev = {a["severity"] for a in actions}
    if C.HIGH in sev:
        return RED
    if C.MEDIUM in sev:
        return AMBER
    return GREEN


def build_executive_summary(result: Dict[str, Any], actions: Optional[List[dict]] = None,
                            top_n: int = 5) -> Dict[str, Any]:
    actions = build_actions(result) if actions is None else actions
    sr = result.get("scoring_result")
    score = _get(sr, "global_score")
    grade = _get(sr, "grade")
    dims = _get(sr, "dimensions", {}) or {}

    by_sev = {s: sum(1 for a in actions if a["severity"] == s) for s in C.SEVERITIES}
    quick_wins = sum(1 for a in actions if a["effort"] == C.QUICK)

    cards = []
    for area, dim_key, desc in CARDS:
        area_actions = [a for a in actions if a["area"] == area]
        dim = dims.get(dim_key) if dim_key else None
        dim_score = _get(dim, "score") if dim is not None else None
        light = light_for_score(dim_score) if dim_score is not None else _light_for_actions(area_actions)
        # an important (High) action never lets the card stay green, whatever the score says
        if any(a["severity"] == C.HIGH for a in area_actions) and light == GREEN:
            light = AMBER
        cards.append({
            "area": area, "description": desc, "score": dim_score, "light": light,
            "actions": len(area_actions),
            "by_severity": {s: sum(1 for a in area_actions if a["severity"] == s) for s in C.SEVERITIES},
            "headline": area_actions[0]["title"] if area_actions else "Nada que arreglar aquí",
        })

    strengths = []
    for d in dims.values():
        strengths.extend(C.strength_label(b) for b in (_get(d, "bonuses_applied", []) or []))

    light = light_for_score(score)
    if not actions:
        sentence = "No hemos encontrado nada que arreglar."
    else:
        n = len(actions)
        sentence = f"Hemos encontrado {n} {'cosa' if n == 1 else 'cosas'} que mejorar"
        extras = []
        if by_sev[C.HIGH]:
            h = by_sev[C.HIGH]
            extras.append(f"{h} {'es importante' if h == 1 else 'son importantes'}")
        if quick_wins:
            extras.append(f"{quick_wins} {'es un arreglo rápido' if quick_wins == 1 else 'son arreglos rápidos'}")
        if extras:
            sentence += ": " + " y ".join(extras)
        sentence += "."

    return {
        "score": score, "grade": grade, "light": light, "verdict": VERDICT[light], "sentence": sentence,
        "totals": {"actions": len(actions), "quick_wins": quick_wins, **by_sev},
        "cards": cards,
        "top_actions": actions[:top_n],
        "strengths": strengths[:4],
    }
