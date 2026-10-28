#!/usr/bin/env python3
"""
Parser for Power BI measures from the TMDL definition.

DAX expressions are analyzed with the lexer/parser in ``parsers/dax_lexer.py``
(no regular expressions over DAX): comments, strings, VAR scopes, escaped
quotes and measures/columns with the same name are handled structurally.

Outputs:
  - measures.json (all measures with metadata, references and anti-patterns)
  - unused_measures.json (preliminary; refined by parse_references.py with
    every model and report consumer)
"""

import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Set, Tuple

from parsers.dax_lexer import ANTIPATTERNS, SEVERITY_ORDER, DaxAnalyzer, DaxCatalog
from parsers.tmdl_reader import TmdlNode, read_tmdl_file


class MeasureParseResult(NamedTuple):
    """Structured return type for parse_measures()."""
    measures: List[Dict[str, Any]]
    unused: List[Dict[str, Any]]
    analysis: Dict[str, Any]


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# DAX FUNCTION WEIGHTS (complexity score)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

DAX_FUNCTIONS: Dict[str, int] = {
    # Aggregations
    "SUM": 1, "COUNT": 1, "AVERAGE": 1, "MIN": 1, "MAX": 1,
    "COUNTA": 1, "COUNTBLANK": 1, "DISTINCTCOUNT": 2,
    # Iterators
    "SUMX": 3, "AVERAGEX": 3, "COUNTX": 3, "MAXX": 3, "MINX": 3,
    "RANKX": 4, "PERCENTILEX.INC": 4, "PERCENTILEX.EXC": 4,
    # Filter context
    "CALCULATE": 3, "CALCULATETABLE": 3,
    "ALL": 2, "ALLEXCEPT": 2, "ALLSELECTED": 2, "KEEPFILTERS": 2,
    "FILTER": 3, "REMOVEFILTERS": 2,
    # Relationships
    "RELATED": 2, "RELATEDTABLE": 2, "USERELATIONSHIP": 3,
    "CROSSFILTER": 3, "TREATAS": 3,
    # Time intelligence
    "TOTALYTD": 3, "TOTALQTD": 3, "TOTALMTD": 3,
    "SAMEPERIODLASTYEAR": 3, "PREVIOUSYEAR": 3, "PREVIOUSMONTH": 3,
    "PARALLELPERIOD": 4, "DATEADD": 3, "DATESYTD": 3,
    # Table functions
    "VALUES": 2, "DISTINCT": 2, "TOPN": 3, "SAMPLE": 3,
    "ADDCOLUMNS": 4, "SELECTCOLUMNS": 3, "SUMMARIZE": 4,
    # Logical
    "IF": 2, "IFERROR": 2, "SWITCH": 3,
    "AND": 1, "OR": 1, "NOT": 1,
    # Divide
    "DIVIDE": 1,
}

# Functions that usually produce text: a missing format string is expected there
_TEXT_FUNCTIONS = {"FORMAT", "CONCATENATEX", "UNICHAR", "CONCATENATE", "COMBINEVALUES", "LEFT", "RIGHT",
                   "MID", "UPPER", "LOWER", "SUBSTITUTE", "REPLACE", "REPT", "TRIM"}


def summarize_antipatterns(items: List[dict]) -> Dict[str, Any]:
    highest = max((i["severity"] for i in items), key=lambda s: SEVERITY_ORDER.get(s, 0), default="NONE")
    return {
        "has_antipatterns": bool(items),
        "antipattern_count": len(items),
        "antipatterns": items,
        "highest_severity": highest,
    }


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# MEASURE PARSER CLASS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

class MeasureParser:
    def __init__(self, tmdl_dir: str):
        self.tmdl_dir = Path(tmdl_dir)
        self.measures: List[Dict[str, Any]] = []
        self.tables = self._load_tables()
        self.catalog = self._build_catalog()
        self.analyzer = DaxAnalyzer(self.catalog)
        # table -> set of column names (kept for backward compatibility)
        self.columns_by_table: Dict[str, Set[str]] = {
            t: set(cols.values()) for t, cols in self.catalog.columns.items()
        }

    def _load_tables(self) -> Dict[str, TmdlNode]:
        tables: Dict[str, TmdlNode] = {}
        tables_dir = self.tmdl_dir / "tables"
        if not tables_dir.exists():
            return tables
        for tmdl_file in sorted(tables_dir.glob("*.tmdl")):
            node = read_tmdl_file(tmdl_file).first("table")
            if node is not None:
                tables[tmdl_file.stem] = node
        return tables

    def _build_catalog(self) -> DaxCatalog:
        catalog = DaxCatalog()
        for stem, node in self.tables.items():
            catalog.add_table(stem, [node.name])
            for column in node.find("column"):
                catalog.add_column(stem, column.name)
            for measure in node.find("measure"):
                catalog.add_measure(stem, measure.name)
        return catalog

    def parse(self) -> List[Dict[str, Any]]:
        for stem, node in self.tables.items():
            for measure in node.find("measure"):
                self.measures.append(self._parse_measure(stem, measure))
        self.measures = self._build_dependency_graph()
        return self.measures

    # ------------------------------------------------------------------
    def _parse_measure(self, table: str, node: TmdlNode) -> Dict[str, Any]:
        name = node.name
        raw = (node.expression or "").strip()
        expression = self._clean_expression(raw)
        analysis = self.analyzer.analyze(raw, table)

        format_string = node.prop("formatString") or ""
        format_definition = node.properties.get("formatStringDefinition")
        format_definition = format_definition if isinstance(format_definition, str) else ""
        is_hidden = node.flag("isHidden")
        description = (node.description or node.prop("description") or "").strip()

        measure_refs = [r for r in analysis.measure_refs() if r.name != name]
        column_refs = analysis.column_refs()

        column_references: Dict[Tuple[str, str], Set[str]] = defaultdict(set)
        for ref in column_refs:
            column_references[(ref.table, ref.name)].update(ref.contexts)
        reference_contexts = Counter(ctx for ref in analysis.references for ctx in ref.contexts)

        antipatterns = list(analysis.antipatterns)
        text_like = bool(_TEXT_FUNCTIONS & set(analysis.functions)) or analysis.operators.get("&", 0) > 0
        if not format_string and not format_definition and not is_hidden and not text_like and raw:
            spec = ANTIPATTERNS["DAX009"]
            antipatterns.append({"code": "DAX009", "name": spec["name"], "severity": spec["severity"],
                                 "occurrences": 1, "fix": spec["fix"], "details": []})

        return {
            "name": name,
            "table": table,
            "expression": expression,
            "expression_raw": raw,
            "description": description,
            "display_folder": node.prop("displayFolder") or "",
            "format_string": format_string,
            "format_string_expression": format_definition,
            "has_dynamic_format_string": bool(format_definition),
            "is_hidden": is_hidden,
            "has_description": bool(description),
            "has_format": bool(format_string or format_definition),
            "complexity_score": self._calculate_complexity(raw, analysis),
            "functions_used": sorted(f for f in analysis.functions if f in DAX_FUNCTIONS),
            "all_functions": dict(sorted(analysis.functions.items())),
            "dependencies": sorted({r.name for r in measure_refs}),
            "dependency_occurrences": dict(Counter(r.name for r in measure_refs)),
            "column_dependencies": sorted({r.name for r in column_refs}),
            "column_references": [
                {"table": t, "column": c, "contexts": sorted(ctx)}
                for (t, c), ctx in sorted(column_references.items())
            ],
            "table_references": sorted({r.table for r in analysis.table_refs()}),
            "unresolved_references": sorted({r.name for r in analysis.unresolved()}),
            "reference_contexts": dict(sorted(reference_contexts.items())),
            "variables_count": len(analysis.variables),
            "token_count": analysis.token_count,
            "fingerprint": analysis.fingerprint,
            "shape_fingerprint": analysis.shape_fingerprint,
            "is_stub": self._is_stub(raw),
            "expression_length": len(expression),
            "antipattern_analysis": summarize_antipatterns(antipatterns),
            "source": {"line": node.line},
        }

    @staticmethod
    def _clean_expression(expr: str) -> str:
        """Single-line version of the expression (kept for display/backward compatibility)."""
        expr = " ".join((expr or "").split())
        return expr or "[Expression not fully captured]"

    @staticmethod
    def _calculate_complexity(raw: str, analysis) -> float:
        """Function weights x occurrences + call nesting + VARs + log(length). No cap."""
        if not raw:
            return 0.0
        func_score = sum(DAX_FUNCTIONS.get(f, 1) * n for f, n in analysis.functions.items())
        nesting_score = analysis.max_nesting * 0.5
        var_score = len(analysis.variables) * 1.5
        length_score = min(math.log10(max(len(" ".join(raw.split())), 1)), 3)
        return round(func_score + nesting_score + var_score + length_score, 2)

    @staticmethod
    def _is_stub(raw: str) -> bool:
        clean = (raw or "").replace("`", "").strip()
        return len(clean) < 5

    # ------------------------------------------------------------------
    def _build_dependency_graph(self) -> List[Dict[str, Any]]:
        """
        Enrich each measure with dependency metrics:
        dependency_depth, dependents_count, dependents, is_base_measure,
        is_leaf_measure, architectural_role, architectural_complexity.
        """
        if not self.measures:
            return self.measures

        names = {m["name"] for m in self.measures}
        depends_on = {m["name"]: {d for d in m.get("dependencies", []) if d in names} for m in self.measures}
        depended_by: Dict[str, Set[str]] = defaultdict(set)
        for name, deps in depends_on.items():
            for dep in deps:
                depended_by[dep].add(name)

        depth_cache: Dict[str, int] = {}
        in_progress: Set[str] = set()

        def get_depth(name: str) -> int:
            if name in depth_cache:
                return depth_cache[name]
            if name in in_progress:
                return 0  # cycle: reported by parse_references.py
            in_progress.add(name)
            deps = depends_on.get(name, set())
            depth = 1 + max((get_depth(d) for d in deps), default=-1) if deps else 0
            in_progress.discard(name)
            depth_cache[name] = depth
            return depth

        for m in self.measures:
            name = m["name"]
            m["dependency_depth"] = get_depth(name)
            m["dependents_count"] = len(depended_by.get(name, set()))
            m["dependents"] = sorted(depended_by.get(name, set()))
            m["is_base_measure"] = not depends_on.get(name)
            m["is_leaf_measure"] = not depended_by.get(name)
            if m["is_base_measure"] and m["dependents_count"] >= 3:
                m["architectural_role"] = "FOUNDATION"
            elif m["is_base_measure"]:
                m["architectural_role"] = "BASE"
            elif m["is_leaf_measure"]:
                m["architectural_role"] = "LEAF"
            else:
                m["architectural_role"] = "INTERMEDIATE"
            m["architectural_complexity"] = round(
                m.get("complexity_score", 0.0) + m["dependents_count"] * 0.3 + m["dependency_depth"] * 0.2, 2
            )
        return self.measures


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# UNUSED MEASURES ANALYZER
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

CLEANUP_REASONS = {
    "SAFE_DELETE": "Stub/incomplete or zero complexity measure — safe to delete",
    "REVIEW_SUGGESTED": "Simple measure likely redundant — review before deleting",
    "DO_NOT_DELETE": "Base measure — preserve even if not in reports (may be used by other reports on the same model)",
    "INVESTIGATE": "Complex measure with no references — investigate for broken or obsolete logic",
}


def _collect_visual_fields(pages: List[Dict]) -> Set[str]:
    """Field names listed in pages.json (preliminary check only)."""
    referenced = set()
    for page in pages or []:
        for visual in page.get("visuals", []):
            for field in visual.get("fields", []):
                name = field if isinstance(field, str) else (
                    (field.get("ref") or field.get("name") or field.get("column") or field.get("measure"))
                    if isinstance(field, dict) else None)
                if not name:
                    continue
                name = str(name).strip()
                if "[" in name and name.endswith("]"):
                    name = name[name.index("[") + 1:-1]
                referenced.add(name)
    return referenced


def _classify_cleanup_risk(measure: Dict[str, Any]) -> str:
    if measure.get("is_stub", False) or measure.get("complexity_score", 0.0) == 0.0:
        return "SAFE_DELETE"
    if measure.get("is_base_measure", False):
        return "DO_NOT_DELETE"
    if measure.get("complexity_score", 0.0) > 10:
        return "INVESTIGATE"
    return "REVIEW_SUGGESTED"


def analyze_unused_measures(
    measures: List[Dict[str, Any]],
    pages: Optional[List[Dict]] = None,
    usage_status: Optional[Dict[str, str]] = None,
    coverage: Optional[Dict[str, bool]] = None,
    limitations: Optional[List[str]] = None,
    scope_note: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Identify unused measures.

    When ``usage_status`` (measure name -> REPORT | INDIRECT | MODEL_ONLY | UNUSED)
    is given (computed by parse_references.py), a measure is unused only when its
    status is UNUSED. Otherwise a preliminary check is done with measure-to-measure
    dependencies and the fields listed in pages.json.
    """
    names = {m["name"] for m in measures}
    if usage_status is not None:
        referenced = {n for n, s in usage_status.items() if s != "UNUSED"}
    else:
        referenced = {d for m in measures for d in m.get("dependencies", []) if d in names}
        referenced |= _collect_visual_fields(pages) & names

    unused = [m for m in measures if m["name"] not in referenced]
    cleanup_candidates = []
    for m in unused:
        risk = _classify_cleanup_risk(m)
        cleanup_candidates.append({
            "name": m["name"],
            "table": m["table"],
            "complexity": m["complexity_score"],
            "is_stub": m.get("is_stub", False),
            "architectural_role": m.get("architectural_role", "UNKNOWN"),
            "dependency_depth": m.get("dependency_depth", 0),
            "cleanup_risk": risk,
            "reason": CLEANUP_REASONS.get(risk, "Review before deletion"),
        })

    if coverage is None:
        coverage = {
            "measure_dependencies": True,
            "visual_fields": bool(pages),
            "tooltip_fields": False,
            "conditional_formatting": False,
            "rls_expressions": False,
            "dynamic_dax_patterns": False,
            "calculated_tables": False,
        }
    if limitations is None:
        limitations = [
            "Preliminary check: only measure-to-measure dependencies and the fields listed in pages.json",
        ]

    summary = {
        "total_measures": len(measures),
        "used_measures": len(names & referenced),
        "unused_measures": len(unused),
        "unused_percentage": round(len(unused) / len(measures) * 100, 1) if measures else 0,
        "analysis_coverage": coverage,
        "analysis_scope_note": scope_note or "Preliminary structural check (refined by the reference analysis).",
        "analysis_limitations": limitations,
        "cleanup_by_risk": {
            "safe_delete": sum(1 for c in cleanup_candidates if c["cleanup_risk"] == "SAFE_DELETE"),
            "review_suggested": sum(1 for c in cleanup_candidates if c["cleanup_risk"] == "REVIEW_SUGGESTED"),
            "investigate": sum(1 for c in cleanup_candidates if c["cleanup_risk"] == "INVESTIGATE"),
            "do_not_delete": sum(1 for c in cleanup_candidates if c["cleanup_risk"] == "DO_NOT_DELETE"),
        },
        "cleanup_candidates": cleanup_candidates,
    }
    return unused, summary


def write_unused_measures(output_dir: Path, analysis: Dict[str, Any], unused: List[Dict[str, Any]]) -> None:
    with open(Path(output_dir) / "unused_measures.json", "w", encoding="utf-8") as f:
        json.dump({"analysis": analysis, "unused_measures": unused}, f, indent=2, ensure_ascii=False)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# PUBLIC API
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def parse_measures(
    tmdl_dir: str,
    output_file: str = None,
    pages: Optional[List[Dict]] = None
) -> MeasureParseResult:
    """Parse measures and run the preliminary unused check.

    Returns:
        MeasureParseResult(measures, unused, analysis)
    """
    parser = MeasureParser(tmdl_dir)
    measures = parser.parse()
    unused, analysis = analyze_unused_measures(measures, pages)

    if output_file:
        output_path = Path(output_file)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(measures, f, indent=2, ensure_ascii=False)
        write_unused_measures(output_path.parent, analysis, unused)

    return MeasureParseResult(measures=measures, unused=unused, analysis=analysis)


if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser(description="Parse Power BI measures (structural DAX analysis).")
    cli.add_argument("tmdl_dir", help="Path to the TMDL definition directory")
    cli.add_argument("output_file", nargs="?", default="measures.json", help="Where to write measures.json")
    args = cli.parse_args()

    result = parse_measures(args.tmdl_dir, args.output_file)
    a = result.analysis
    print(f"Measures: {a['total_measures']} | preliminary unused: {a['unused_measures']} ({a['unused_percentage']}%)")
