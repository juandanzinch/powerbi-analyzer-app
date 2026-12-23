#!/usr/bin/env python3
"""
Base class for documentation generators with shared utilities.

Provides:
- Data loading from JSON intermediates
- Common helper methods for escaping, analyzing unused items
- Column usage analysis
- Measures analysis
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class DocPaths:
    """Manages directory structure for outputs."""
    output_dir: Path

    @property
    def data_dir(self) -> Path:
        return self.output_dir / "data"

    @property
    def reports_dir(self) -> Path:
        return self.output_dir / "reports"

    @property
    def graphs_dir(self) -> Path:
        return self.output_dir / "graphs"


class BaseDocumentationGenerator:
    """
    Base class for documentation generators.
    
    Provides:
    - Data loading from JSON intermediates
    - Helper methods for common operations
    - Analysis utilities (unused detection, column usage, etc.)
    - Shared visualizations section (charts rendered by the pipeline)
    """

    # (file stem in graphs/, section title) in display order
    CHART_TITLES: tuple[tuple[str, str], ...] = (
        ("relationship_graph", "Relationship Diagram"),
        ("schema_distribution", "Schema Distribution"),
        ("complexity_heatmap", "Complexity & Performance Profile"),
        ("datatype_distribution", "Column Data Types"),
        ("measure_dependency", "Measure Reference Network"),
    )

    def __init__(self, output_dir: Path, pbip_name: str):
        self.paths = DocPaths(output_dir=Path(output_dir))
        self.pbip_name = pbip_name

        # Ensure expected folders exist
        self.paths.data_dir.mkdir(parents=True, exist_ok=True)
        self.paths.reports_dir.mkdir(parents=True, exist_ok=True)

        # Loaded data
        self.tables_raw: Any = []
        self.relationships_raw: Any = []
        self.measures_raw: Any = []
        self.pages_raw: Any = []
        self.datasources_raw: Any = []
        self.column_usage_raw: Any = []
        self.analysis_data: dict[str, Any] = {}
        self.unused_measures_raw: Any = {}
        self.model_structure: dict[str, Any] = {}
        self.references: dict[str, Any] = {}
        self.power_query: dict[str, Any] = {}
        self.storage: dict[str, Any] = {}
        self.lineage: dict[str, Any] = {}
    # ============================
    # Data Loading
    # ============================
    
    def load_all_data(self) -> None:
        """Load all JSON intermediates from data/ directory."""
        self.tables_raw = self._load_json("tables.json", default=[])
        self.relationships_raw = self._load_json("relationships.json", default=[])
        self.measures_raw = self._load_json("measures.json", default=[])
        self.pages_raw = self._load_json("pages.json", default=[])
        self.datasources_raw = self._load_json("datasources.json", default=[])
        self.column_usage_raw = self._load_json("column_usage.json", default=[])
        self.analysis_data = self._load_json("classifications.json", default={})
        self.unused_measures_raw = self._load_json("unused_measures.json", default={})
        structure = self._load_json("model_structure.json", default={})
        self.model_structure = structure if isinstance(structure, dict) else {}
        references = self._load_json("references.json", default={})
        self.references = references if isinstance(references, dict) else {}
        for attr, filename in (("power_query", "power_query.json"), ("storage", "storage.json"),
                               ("lineage", "lineage.json")):
            data = self._load_json(filename, default={})
            setattr(self, attr, data if isinstance(data, dict) else {})

        # Normalize data structures
        self.tables_data = self._as_list(self.tables_raw, "tables")
        self.relationships_data = self._as_list(self.relationships_raw, "relationships")
        self.measures_data = self._as_list(self.measures_raw, "measures")
        self.pages_data = self._as_list(self.pages_raw, "pages")
        self.column_usage_data = self._as_list(self.column_usage_raw, "column_usage")
        self.datasources_data = self._as_list(self.datasources_raw, "datasources")

    def _load_json(self, filename: str, default: Any) -> Any:
        """Load JSON file from data directory."""
        path = self.paths.data_dir / filename
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        return default

    def _visualizations_markdown(self) -> list[str]:
        """
        Visualizations section shared by the technical and extended documents.

        Charts are embedded only if the pipeline produced them. Relative paths
        assume the document lives in reports/ and the charts in graphs/.
        """
        lines: list[str] = ["## Visualizations", ""]
        found = False
        for name, title in self.CHART_TITLES:
            if not (self.paths.graphs_dir / f"{name}.png").exists():
                continue
            found = True
            lines += [f"### {title}", "", f"![{title}](../graphs/{name}.png)", ""]
            if (self.paths.graphs_dir / f"{name}.html").exists():
                lines += [f"[Interactive version](../graphs/{name}.html)", ""]
        if not found:
            lines += ["_No charts were generated for this model._", ""]
        return lines

    def _as_list(self, data: Any, key: str) -> list[dict[str, Any]]:
        """
        Normalize parser outputs to list format.
        
        Supports:
        - Old contract: [...]
        - New contract: {"key": [...]}
        - Invalid/missing data: []
        """
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]

        if isinstance(data, dict):
            values = data.get(key, [])
            if isinstance(values, list):
                return [item for item in values if isinstance(item, dict)]

        return []

    # ============================
    # Common Helpers
    # ============================

    def _escape_md_cell(self, value: Any) -> str:
        """Escape markdown table cell content."""
        text = "" if value is None else str(value)
        return text.replace("\n", " ").replace("|", "\\|").strip()

    def _get_summary(self, raw_data: Any) -> dict[str, Any]:
        """Extract summary section from structured parser outputs."""
        if isinstance(raw_data, dict):
            summary = raw_data.get("summary", {})
            if isinstance(summary, dict):
                return summary
        return {}

    # ============================
    # Table Column Usage
    # ============================

    def _get_table_usage_rows(self) -> list[dict[str, Any]]:
        """Return per-table usage rows from column_usage.json."""
        if isinstance(self.column_usage_data, dict):
            rows = self.column_usage_data.get("table_usage", [])
            if isinstance(rows, list):
                return [row for row in rows if isinstance(row, dict)]
        return []

    def _get_table_usage_summary(self) -> dict[str, Any]:
        """Return table usage summary from column_usage.json."""
        if isinstance(self.column_usage_data, dict):
            summary = self.column_usage_data.get("summary", {})
            if isinstance(summary, dict):
                return summary
        return {}

    # ============================
    # Measures Analysis
    # ============================

    def _get_measures_summary(self) -> dict[str, Any]:
        """Get overall measures statistics from unused_measures.json."""
        analysis = {}
        if isinstance(self.unused_measures_raw, dict):
            analysis = self.unused_measures_raw.get("analysis", {})
        
        return {
            "total_measures": analysis.get("total_measures", len(self.measures_data)),
            "used_measures": analysis.get("used_measures", 0),
            "unused_measures": analysis.get("unused_measures", 0),
            "unused_percentage": analysis.get("unused_percentage", 0.0),
        }

    def _get_unused_measures_list(self) -> list[dict[str, Any]]:
        """Get list of unused measures (cleanup candidates)."""
        if not isinstance(self.unused_measures_raw, dict):
            return []
        
        cleanup = self.unused_measures_raw.get("analysis", {})
        candidates = cleanup.get("cleanup_candidates", [])
        
        if isinstance(candidates, list):
            return [item for item in candidates if isinstance(item, dict)]
        
        return []

    def _get_unused_measures_by_complexity(self, limit: int = 5) -> list[dict[str, Any]]:
        """Get unused measures sorted by complexity (highest first)."""
        unused = self._get_unused_measures_list()
        unused_sorted = sorted(unused, key=lambda x: x.get("complexity", 0), reverse=True)
        return unused_sorted[:limit]

    # ============================
    # Column and Measure References
    # ============================

    REFERENCES_NOTE = (
        "> Structural analysis of DAX expressions (parsed with a DAX tokenizer, not text search), "
        "model metadata and report definition files. It shows where each column and measure is "
        "referenced; it does not measure query performance or data volume."
    )

    CONSUMER_LABELS = {
        "measure": "Measure (DAX)", "calculated_column": "Calculated column (DAX)",
        "calculated_table": "Calculated table (DAX)", "field_parameter": "Field parameter",
        "calculation_item": "Calculation item", "rls_filter": "Security role filter (RLS)",
        "dynamic_format_string": "Dynamic format string", "relationship": "Relationship key",
        "sort_by_column": "Sort by column", "group_by": "Group by column",
        "hierarchy_level": "Hierarchy level", "visual_field": "Visual field", "slicer": "Slicer",
        "visual_filter": "Visual-level filter", "page_filter": "Page-level filter",
        "report_filter": "Report-level filter", "tooltip_filter": "Tooltip page filter",
        "drillthrough_filter": "Drillthrough filter", "conditional_formatting": "Conditional formatting",
        "visual_sort": "Visual sort", "bookmark": "Bookmark", "mobile_layout": "Mobile layout",
        "visual_state": "Visual expand/collapse state", "format_selector": "Formatting selector (not usage)",
    }

    CONTEXT_LABELS = {
        "filter": "Filter argument (CALCULATE / FILTER / filter modifiers)",
        "filter_inspection": "Filter inspection (SELECTEDVALUE, ISFILTERED, VALUES...)",
        "value": "Plain value / scalar expression", "aggregation": "Aggregation (SUM, MAX...)",
        "iterator": "Iterator (SUMX, FILTER row context...)", "time_intelligence": "Time intelligence",
        "grouping": "Grouping (SUMMARIZE, GROUPBY...)", "userelationship": "USERELATIONSHIP",
        "crossfilter": "CROSSFILTER", "treatas": "TREATAS", "related": "RELATED / RELATEDTABLE",
        "nameof": "NAMEOF",
    }

    def _references_markdown(self, detailed: bool) -> list[str]:
        """Column and measure reference section shared by the technical and extended documents."""
        r = self.references
        if not r:
            return []
        esc = self._escape_md_cell
        summary = r.get("summary", {}) or {}
        labels = r.get("status_labels", {}) or {}
        limit = 30 if detailed else 10
        lines = ["---", "## Column and Measure References", "", self.REFERENCES_NOTE, ""]

        # Status
        ms, cs = summary.get("measures_by_status", {}) or {}, summary.get("columns_by_status", {}) or {}
        lines += ["### Usage Status", "", "| Status | Meaning | Measures | Columns |", "|---|---|---|---|"]
        for status, meaning in labels.items():
            lines.append(f"| {status} | {esc(meaning)} | {ms.get(status, 0)} | {cs.get(status, 0)} |")
        lines += ["", f"- Measures only referenced by other UNUSED measures: "
                       f"{summary.get('measures_only_used_by_unused_chain', 0)}",
                  "- Columns of auto date/time tables are excluded.", ""]

        # Report consumers
        files = summary.get("report_files_read", {}) or {}
        lines += ["### Where the Report Uses Fields", "",
                  "Files read: " + ", ".join(f"{v} {k}" for k, v in files.items()), "",
                  "| Consumer | References |", "|---|---|"]
        for ctype, count in sorted((summary.get("report_consumers_by_type", {}) or {}).items(), key=lambda x: -x[1]):
            lines.append(f"| {esc(self.CONSUMER_LABELS.get(ctype, ctype))} | {count} |")
        lines.append("")

        # DAX contexts
        contexts = summary.get("column_reference_contexts", {}) or {}
        if contexts:
            lines += ["### How DAX References Columns", "", "| Context | References |", "|---|---|"]
            lines += [f"| {esc(self.CONTEXT_LABELS.get(k, k))} | {v} |"
                      for k, v in sorted(contexts.items(), key=lambda x: -x[1])]
            lines.append("")

        # Graph metrics
        g = r.get("graph_metrics", {}) or {}
        lines += ["### Dependency Graph", "",
                  f"- **Longest measure chain:** {g.get('max_chain_depth', 0)} levels"
                  + (f" ({esc(' > '.join(g.get('longest_chain', [])))})" if g.get("longest_chain") else ""),
                  f"- **Circular references (cycles):** {g.get('cycle_count', 0)}"]
        for cycle in (g.get("cycles") or [])[:5]:
            lines.append(f"  - {esc(' > '.join(cycle))}")
        bridges = g.get("bridge_measures", []) or []
        if bridges:
            lines += ["", "Bridge measures (many dependency paths pass through them):", "",
                      "| Measure | Table | Depends on | Used by |", "|---|---|---|---|"]
            lines += [f"| {esc(b['name'])} | {esc(b['table'])} | {b.get('depends_on', 0)} | {b.get('used_by', 0)} |"
                      for b in bridges[:limit]]
        lines.append("")

        blast = r.get("blast_radius_top", []) or []
        if blast:
            lines += ["### Change Impact (Blast Radius)", "",
                      "Objects whose change affects the most report elements (direct and through other measures).", "",
                      "| Type | Object | Visuals | Pages | Bookmarks | Measures |", "|---|---|---|---|---|---|"]
            for b in blast[:limit]:
                obj = f"{b['table']}[{b['name']}]" if b["object_type"] == "column" else f"[{b['name']}]"
                lines.append(f"| {b['object_type']} | {esc(obj)} | {b['visuals']} | {b['pages']} | "
                             f"{b['bookmarks']} | {b['measures']} |")
            lines.append("")

        # Duplicates
        dup = r.get("duplicates", {}) or {}
        identical, same = dup.get("identical_groups", []) or [], dup.get("same_structure_groups", []) or []
        lines += ["### Duplicate Measures", "",
                  f"- **Identical logic** (same expression after removing comments, spacing and VAR names): {len(identical)} groups",
                  f"- **Same structure** (same expression except literal values): {len(same)} groups", ""]
        rows = [("Identical", grp) for grp in identical] + ([("Same structure", grp) for grp in same] if detailed else [])
        if rows:
            lines += ["| Kind | Measures |", "|---|---|"]
            lines += [f"| {kind} | {esc(', '.join(m['name'] for m in grp['measures']))} |" for kind, grp in rows[:limit]]
            lines.append("")

        # Anti-patterns
        ap = r.get("antipatterns", {}) or {}
        catalog, by_code = ap.get("catalog", {}) or {}, ap.get("by_code", {}) or {}
        if by_code:
            lines += ["### DAX Anti-Patterns", "", "| Code | Pattern | Severity | Objects | Fix |", "|---|---|---|---|---|"]
            for code in sorted(by_code):
                c = catalog.get(code, {})
                lines.append(f"| {code} | {esc(c.get('name', ''))} | {c.get('severity', '')} | {by_code[code]} | "
                             f"{esc(c.get('fix', ''))} |")
            lines.append("")
            if detailed:
                items = [i for i in ap.get("items", []) or [] if i.get("severity") in ("HIGH", "MEDIUM")]
                if items:
                    lines += ["| Code | Object | Detail |", "|---|---|---|"]
                    for i in items[:60]:
                        lines.append(f"| {i['code']} | {esc(i.get('table', ''))}[{esc(i.get('object', ''))}] | "
                                     f"{esc('; '.join(i.get('details', []) or [])[:200])} |")
                    lines.append("")

        review = r.get("calculated_column_review", []) or []
        if review:
            lines += ["### Calculated Column Review", "", "| Code | Column | Finding |", "|---|---|---|"]
            lines += [f"| {c['code']} | {esc(c['table'])}[{esc(c['column'])}] | {esc(c['finding'])} |"
                      for c in review[:limit if not detailed else len(review)]]
            lines.append("")

        broken = (r.get("report", {}) or {}).get("broken_references", []) or []
        if broken:
            lines += ["### Report Fields Missing from the Model", "",
                      "Fields referenced by the report definition that do not exist in this semantic model "
                      "(renamed or deleted objects). Visuals or bookmarks using them show errors or are stale.", "",
                      "| Field | Occurrences | Used as | Pages | Bookmarks |", "|---|---|---|---|---|"]
            for b in broken[:limit]:
                used_as = ", ".join(self.CONSUMER_LABELS.get(k, k) for k in (b.get("consumer_types") or {}))
                lines.append(f"| {esc(b.get('table', ''))}[{esc(b.get('name', ''))}] | {b.get('occurrences', 1)} | "
                             f"{esc(used_as or b.get('consumer_type', ''))} | {esc(', '.join(b.get('pages', []) or []) or b.get('page_name', ''))} | "
                             f"{b.get('bookmarks', 0) if isinstance(b.get('bookmarks'), int) else ''} |")
            if len(broken) > limit:
                lines.append(f"\n_{len(broken) - limit} more fields not shown._")
            lines.append("")

        unresolved = r.get("unresolved_references", []) or []
        if unresolved:
            lines += ["### Unresolved DAX References", "", "| Consumer | Reference |", "|---|---|"]
            lines += [f"| {esc(u['consumer'])} | [{esc(u['reference'])}] |" for u in unresolved[:limit]]
            lines.append("")

        limitations = r.get("limitations", []) or []
        if limitations:
            lines += ["### Limitations", ""] + [f"- {esc(item)}" for item in limitations] + [""]
        return lines

    # ============================
    # Data Sources, Power Query, Storage and Lineage
    # ============================

    LINEAGE_NOTE = (
        "> Structural analysis of the M code (Power Query), partitions and report files. Sources are not "
        "contacted and queries are not executed. Lineage goes from the source object named in the model "
        "(table, view, file) to the report page."
    )

    def _lineage_markdown(self, detailed: bool) -> list[str]:
        """Data sources, lineage, Power Query and storage mode section shared by both documents."""
        lin, pq, st = self.lineage, self.power_query, self.storage
        if not (lin or pq or st):
            return []
        esc = self._escape_md_cell
        limit = 60 if detailed else 15
        lines = ["---", "## Data Sources and Lineage", "", self.LINEAGE_NOTE, ""]

        ls = lin.get("summary", {}) or {}
        if lin:
            conf = ls.get("edges_by_confidence", {}) or {}
            labels = lin.get("confidence_labels", {}) or {}
            lines += [
                "### Lineage Summary", "",
                "Path: source system > source object > Power Query query > table > column > measure > visual > page.", "",
                f"- **Source systems:** {ls.get('source_systems', 0)} | **Source objects:** {ls.get('source_objects', 0)} "
                f"({ls.get('source_objects_used_in_report', 0)} reach the report)",
                f"- **Tables with an identified source:** {ls.get('tables_with_source', 0)} of {len(lin.get('tables', []))}",
                f"- **Data columns linked to a source column:** {ls.get('data_columns_with_source_column', 0)} of "
                f"{ls.get('data_columns', 0)} (database sources only)",
                "", "| Link confidence | Meaning | Links |", "|---|---|---|"]
            lines += [f"| {k} | {esc(labels.get(k, ''))} | {conf.get(k, 0)} |" for k in ("declared", "parsed", "inferred")]
            lines.append("")

        params = pq.get("parameters", []) or []
        if params:
            lines += ["### Parameters", "", "Values are substituted into the queries that use them to show the real endpoint.", "",
                      "| Parameter | Type | Current value | Used by |", "|---|---|---|---|"]
            for p in params:
                used = ", ".join(p.get("used_by", []) or []) or "Not used by any query"
                lines.append(f"| {esc(p['name'])} | {esc(p.get('type') or '')} | `{esc(p.get('value'))}` | {esc(used)} |")
            lines.append("")

        sources = lin.get("sources", []) or []
        if sources:
            lines += ["### Source Objects and Report Impact", "",
                      "| Source object | System | Queries | Tables | Measures | Visuals | Pages |", "|---|---|---|---|---|---|---|"]
            ordered = sorted(sources, key=lambda s: (s.get("category") == "power_query", -s.get("visuals", 0)))
            shown = ordered if detailed else [s for s in ordered if s.get("category") != "power_query"][:limit]
            for s in shown:
                lines.append(f"| {esc(s['object'])} | {esc(s['system'])} | {esc(', '.join(s.get('queries', [])))} | "
                             f"{len(s.get('tables', []))} | {s.get('measures', 0)} | {s.get('visuals', 0)} | "
                             f"{len(s.get('pages', []))} |")
            if not detailed:
                embedded = sum(1 for s in sources if s.get("category") == "power_query")
                if embedded:
                    lines.append(f"\n_{embedded} tables with data embedded in Power Query (Enter Data / #table) are "
                                 "listed in the extended documentation._")
            unused = ls.get("source_objects_not_used_in_report", []) or []
            if unused:
                lines += ["", f"**Source objects that do not reach any visual, page or bookmark ({len(unused)}):** "
                          + esc(", ".join(unused[:limit])) + (" ..." if len(unused) > limit else ""),
                          "", "_Tables that only hold measures appear here: their measures do not read the table data._"]
            lines.append("")

        tables = lin.get("tables", []) or []
        if tables and detailed:
            lines += ["### Table Lineage", "",
                      "| Table | Storage mode | Source objects | Queries | Parameters | Visuals | Pages |",
                      "|---|---|---|---|---|---|---|"]
            for t in sorted(tables, key=lambda x: x["table"].lower()):
                src = t.get("source_objects", []) or [f"(from tables: {', '.join(t.get('upstream_tables', [])[:3])})"
                                                       if t.get("upstream_tables") else "-"]
                lines.append(f"| {esc(t['table'])} | {esc(t.get('storage_mode') or '')} | {esc(', '.join(src[:4]))} | "
                             f"{esc(', '.join(t.get('queries', [])[:4]))} | {esc(', '.join(t.get('parameters', [])))} | "
                             f"{t.get('visuals', 0)} | {len(t.get('pages', []))} |")
            lines.append("")
        no_source = ls.get("tables_without_source", []) or []
        if no_source:
            lines += [f"Tables without any upstream source or table: {esc(', '.join(no_source))}", ""]

        if pq:
            s = pq.get("summary", {}) or {}
            roles = pq.get("role_labels", {}) or {}
            lines += ["### Power Query Analysis", "",
                      "| Query role | Queries |", "|---|---|"]
            lines += [f"| {esc(roles.get(k, k))} | {v} |" for k, v in (s.get("queries_by_role", {}) or {}).items()]
            lines += ["",
                      f"- **Applied steps (loaded and staging queries):** {s.get('total_steps', 0)} "
                      f"(max {s.get('max_steps', 0)} in one query)",
                      f"- **References between queries:** {s.get('query_references', 0)}",
                      f"- **Queries on sources that support query folding:** {s.get('foldable_queries', 0)} "
                      f"({s.get('queries_with_folding_risks', 0)} with steps that stop folding)", ""]
            refs = pq.get("query_references", []) or []
            if refs and detailed:
                lines += ["| Query | Is used by |", "|---|---|"]
                grouped: dict[str, list[str]] = {}
                for e in refs:
                    grouped.setdefault(e["from"], []).append(e["to"])
                lines += [f"| {esc(k)} | {esc(', '.join(v))} |" for k, v in sorted(grouped.items())]
                lines.append("")
            findings = pq.get("findings", []) or []
            catalog = pq.get("finding_catalog", {}) or {}
            if findings:
                lines += ["| Code | Finding | Severity | Query | Step | Detail |", "|---|---|---|---|---|---|"]
                for f in findings[:limit]:
                    lines.append(f"| {f['code']} | {esc(f['name'])} | {f['severity']} | {esc(f['query'])} | "
                                 f"{esc(f.get('step') or '')} | {esc(f['detail'])} |")
                lines += ["", "| Code | How to fix |", "|---|---|"]
                lines += [f"| {c} | {esc(catalog.get(c, {}).get('fix', ''))} |"
                          for c in sorted({f['code'] for f in findings})]
                lines.append("")
            else:
                lines += ["No Power Query findings.", ""]

        if st:
            s = st.get("summary", {}) or {}
            mode_labels = st.get("mode_labels", {}) or {}
            lines += ["### Storage Modes", "",
                      f"- **Model default mode:** {esc(mode_labels.get(s.get('default_mode'), s.get('default_mode')))}",
                      f"- **Composite model:** {self._yes_no(s.get('is_composite'))}",
                      f"- **Dual tables:** {len(s.get('dual_tables', []))} | **Direct Lake tables:** "
                      f"{len(s.get('direct_lake_tables', []))} | **Aggregation tables:** {len(s.get('aggregation_tables', []))}",
                      f"- **Incremental refresh (refresh policy):** {len(s.get('incremental_refresh_tables', []))} table(s)"
                      + (f" - {esc(', '.join(s['incremental_refresh_tables']))}" if s.get("incremental_refresh_tables") else ""),
                      "", "| Storage mode | Tables | Partitions |", "|---|---|---|"]
            tm, pm = s.get("tables_by_mode", {}) or {}, s.get("partitions_by_mode", {}) or {}
            for mode in sorted(set(tm) | set(pm)):
                lines.append(f"| {esc(mode_labels.get(mode, mode))} | {tm.get(mode, 0)} | {pm.get(mode, 0)} |")
            lines.append("")
            if detailed:
                inc = [t for t in st.get("tables", []) if t["incremental_refresh"]["configured"]]
                if inc:
                    lines += ["| Table | Policy | Filters by RangeStart/RangeEnd |", "|---|---|---|"]
                    for t in inc:
                        pol = t["incremental_refresh"].get("policy") or {}
                        lines.append(f"| {esc(t['table'])} | {esc(', '.join(f'{k}={v}' for k, v in pol.items()))} | "
                                     f"{self._yes_no(t['incremental_refresh']['filters_by_range'])} |")
                    lines.append("")
                aggs = [t for t in st.get("tables", []) if t.get("aggregation")]
                if aggs:
                    lines += ["| Aggregation table | Detail tables | Columns |", "|---|---|---|"]
                    for t in aggs:
                        lines.append(f"| {esc(t['table'])} | {esc(', '.join(t['aggregation']['base_tables']))} | "
                                     f"{len(t['aggregation']['columns'])} |")
                    lines.append("")
            findings = st.get("findings", []) or []
            if findings:
                lines += ["| Code | Finding | Severity | Table | Detail | How to fix |", "|---|---|---|---|---|---|"]
                lines += [f"| {f['code']} | {esc(f['name'])} | {f['severity']} | {esc(f.get('table') or '-')} | "
                          f"{esc(f['detail'])} | {esc(f['fix'])} |" for f in findings[:limit]]
                lines.append("")

        limitations = (lin.get("limitations", []) or []) + (pq.get("limitations", []) or [])
        if limitations:
            lines += ["### Lineage Limitations", ""] + [f"- {esc(item)}" for item in limitations] + [""]
        return lines

    # ============================
    # Model Structure
    # ============================

    STRUCTURE_NOTE = (
        "> Structural analysis of the TMDL definition files. No data is loaded or profiled: "
        "findings describe how the model is defined, not how much memory it uses."
    )

    @staticmethod
    def _yes_no(value: Any) -> str:
        if value is None:
            return "Not defined"
        return "Yes" if value else "No"

    def _structure_markdown(self, detailed: bool) -> list[str]:
        """Model structure section shared by the technical and extended documents."""
        s = self.model_structure
        if not s:
            return []
        esc = self._escape_md_cell
        model = s.get("model", {}) or {}
        auto = s.get("auto_date_time", {}) or {}
        summary = s.get("summary", {}) or {}

        lines = ["---", "## Model Structure", "", self.STRUCTURE_NOTE, ""]

        lines += ["### Model Settings", "", "| Setting | Value |", "|---------|-------|"]
        lines += [
            f"| Culture | {esc(model.get('culture') or 'Not defined')} |",
            f"| Auto date/time | {'Enabled' if model.get('auto_date_time_enabled') else 'Disabled' if model.get('auto_date_time_enabled') is False else 'Not defined'} |",
            f"| Discourage implicit measures | {self._yes_no(model.get('discourage_implicit_measures'))} |",
            f"| Default storage mode | {esc(model.get('default_mode') or 'Not defined (Import)')} |",
            f"| Query groups | {esc(', '.join(model.get('query_groups', [])) or 'None')} |",
            f"| Data access options | {esc(', '.join(model.get('data_access_options', [])) or 'None')} |",
            "",
        ]

        generated = auto.get("local_date_table_count", 0) + auto.get("template_table_count", 0)
        lines += ["### Auto Date/Time Tables", ""]
        if generated:
            lines += [
                f"- **Generated tables:** {generated} ({auto.get('local_date_table_count', 0)} LocalDateTable, "
                f"{auto.get('template_table_count', 0)} DateTableTemplate) — "
                f"{auto.get('footprint_share_of_tables', 0)}% of all tables",
                f"- **Generated columns / hierarchies / relationships:** {auto.get('generated_columns', 0)} / "
                f"{auto.get('generated_hierarchies', 0)} / {auto.get('generated_relationships', 0)}",
                f"- **Date columns that trigger them:** {len(auto.get('source_columns', []))}",
                f"- **Recommendation:** {auto.get('recommendation')}",
                "",
            ]
            if detailed and auto.get("source_columns"):
                lines += ["| Source Table | Date Column | Generated Table |", "|---|---|---|"]
                lines += [f"| {esc(c['table'])} | {esc(c['column'])} | {esc(c.get('local_date_table') or '')} |"
                          for c in auto["source_columns"]]
                lines.append("")
        else:
            lines += ["- No auto-generated date tables found.", ""]

        roles = s.get("roles", []) or []
        lines += ["### Security Roles (RLS / OLS)", ""]
        if roles:
            lines += [
                f"- **Roles:** {len(roles)} | **With row filters (RLS):** {summary.get('roles_with_row_filters', 0)} "
                f"| **With object security (OLS):** {summary.get('roles_with_object_security', 0)}",
                "",
            ]
            secured = [r for r in roles if r.get("table_permissions")]
            if secured:
                lines += ["| Role | Table | Row Filter (DAX) | Object Security |", "|---|---|---|---|"]
                for role in secured:
                    for perm in role["table_permissions"]:
                        ols = perm.get("metadata_permission") or ", ".join(
                            f"{c['column']}={c['metadata_permission']}" for c in perm.get("column_permissions", []))
                        lines.append(f"| {esc(role['name'])} | {esc(perm['table'])} | "
                                     f"`{esc(perm.get('filter_expression', ''))[:200]}` | {esc(ols)} |")
                lines.append("")
            elif detailed:
                lines += ["Roles without table permissions: " + esc(", ".join(r["name"] for r in roles)), ""]
        else:
            lines += ["- No security roles defined.", ""]

        hierarchies = (s.get("hierarchies", {}) or {}).get("user_defined", [])
        lines += ["### User-Defined Hierarchies", ""]
        if hierarchies:
            lines += ["| Table | Hierarchy | Levels |", "|---|---|---|"]
            lines += [f"| {esc(h['table'])} | {esc(h['name'])} | {esc(' > '.join(h['levels']))} |" for h in hierarchies]
            lines.append("")
        else:
            lines += ["- No user-defined hierarchies (auto date/time hierarchies excluded).", ""]

        groups = s.get("calculation_groups", []) or []
        lines += ["### Calculation Groups", ""]
        if groups:
            lines += ["| Table | Precedence | Items |", "|---|---|---|"]
            lines += [f"| {esc(g['table'])} | {g.get('precedence', '')} | "
                      f"{esc(', '.join(i['name'] for i in g['items']))} |" for g in groups]
            lines.append("")
        else:
            lines += ["- No calculation groups defined.", ""]

        params = s.get("field_parameters", []) or []
        lines += ["### Field Parameters", ""]
        if params:
            lines += ["| Table | Options | Distinct Fields | Referenced Fields |", "|---|---|---|---|"]
            for p in params:
                fields = sorted({f"{f['table']}[{f['object']}]" for f in p.get("fields", [])})
                shown = ", ".join(fields[:8]) + (f" (+{len(fields) - 8} more)" if len(fields) > 8 else "")
                lines.append(f"| {esc(p['table'])} | {p.get('field_count', 0)} | "
                             f"{p.get('distinct_objects', len(fields))} | {esc(shown)} |")
            lines.append("")
        else:
            lines += ["- No field parameters defined.", ""]

        perspectives = s.get("perspectives", []) or []
        cultures = s.get("cultures", []) or []
        lines += ["### Perspectives and Translations", ""]
        lines.append(f"- **Perspectives:** {len(perspectives)}"
                     + (f" ({esc(', '.join(p['name'] for p in perspectives))})" if perspectives else ""))
        for c in cultures:
            t = c.get("translations", {})
            lines.append(f"- **Culture {esc(c['name'])}:** {t.get('captions', 0)} translated captions, "
                         f"{t.get('descriptions', 0)} descriptions, {t.get('display_folders', 0)} display folders"
                         f"{' (linguistic metadata present)' if c.get('has_linguistic_metadata') else ''}")
        if not cultures:
            lines.append("- **Cultures:** none")
        lines.append("")

        if detailed:
            lines.extend(self._property_coverage_markdown(s.get("property_coverage", {}) or {}))
        lines.extend(self._structural_findings_markdown(s.get("structural_findings", []) or [], detailed))
        return lines

    def _property_coverage_markdown(self, coverage: dict[str, Any]) -> list[str]:
        if not coverage:
            return []
        lines = ["### Metadata Property Coverage", "", f"_{coverage.get('scope_note', '')}_", "",
                 "| Object | Property | Count | % |", "|---|---|---|---|"]
        labels = {
            "with_description": "Description", "with_display_folder": "Display folder",
            "with_sort_by_column": "Sort by column", "with_data_category": "Data category",
            "hidden": "Hidden", "not_available_in_mdx": "Not available in MDX",
            "data_type_not_declared": "Data type not declared",
            "numeric_or_date_with_format_string": "Format string (numeric/date columns)",
            "marked_as_date_table": "Marked as date table", "with_format_string": "Format string",
            "with_dynamic_format_string": "Dynamic format string",
        }
        for obj in ("tables", "columns", "measures"):
            section = coverage.get(obj, {}) or {}
            for key, label in labels.items():
                value = section.get(key)
                if isinstance(value, dict) and "count" in value:
                    lines.append(f"| {obj.title()} ({section.get('total', 0)}) | {label} | "
                                 f"{value['count']} | {value.get('percentage', 0)}% |")
        lines.append("")
        return lines

    def _structural_findings_markdown(self, findings: list[dict[str, Any]], detailed: bool) -> list[str]:
        esc = self._escape_md_cell
        lines = ["### Structural Findings", ""]
        if not findings:
            return lines + ["- No structural findings.", ""]

        by_rule: dict[str, list[dict[str, Any]]] = {}
        for f in findings:
            by_rule.setdefault(f["rule_id"], []).append(f)
        lines += ["| Rule | Severity | Category | Findings | Recommendation |", "|---|---|---|---|---|"]
        for rule_id, items in by_rule.items():
            first = items[0]
            lines.append(f"| {rule_id} | {first['severity']} | {esc(first['category'])} | {len(items)} | "
                         f"{esc(first['recommendation'])} |")
        lines.append("")

        listed = findings if detailed else [f for f in findings if f["severity"] == "WARNING"]
        if listed:
            lines += ["| Rule | Severity | Table | Object | Finding |", "|---|---|---|---|---|"]
            lines += [f"| {f['rule_id']} | {f['severity']} | {esc(f['table'])} | {esc(f['object'])} | "
                      f"{esc(f['message'])} |" for f in listed]
            lines.append("")
        return lines
