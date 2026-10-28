#!/usr/bin/env python3
"""
Unified reference analysis (lineage) for columns and measures.

Structural analysis only: DAX is tokenized and parsed (parsers/dax_lexer.py),
report files are read as JSON (parsers/parse_report_references.py). Nothing is
executed against data.

Consumers covered:
  * DAX: measures, dynamic format strings, calculated columns, calculated tables,
    field parameters (NAMEOF), calculation items, RLS row filters
  * Model structure: relationships, sort-by-column, hierarchy levels, group-by columns
  * Report: visual fields, slicers, sorts, visual/page/report filters, drillthrough,
    tooltip pages, conditional formatting, bookmarks, mobile layout

Outputs:
  - references.json
  - measures.json / unused_measures.json are refreshed with the usage status
"""

from __future__ import annotations

import itertools
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import networkx as nx

from parsers.dax_lexer import ANTIPATTERNS, AGGREGATIONS, AGG_ITERATORS, CONTEXT_TRANSITION, RELATED_FUNCS, \
    DaxAnalyzer, DaxCatalog
from parsers.parse_measures import analyze_unused_measures, summarize_antipatterns, write_unused_measures
from parsers.parse_model_structure import ModelStructureParser
from parsers.parse_report_references import NON_USAGE_CONSUMERS, ReportReferenceExtractor
from parsers.tmdl_reader import unquote_name

REPORT_NODE_TYPES = {"visual", "page", "report", "bookmark"}

STATUS_LABELS = {
    "REPORT": "Used directly by the report (visual, filter, bookmark...)",
    "INDIRECT": "Reaches the report through other measures/columns",
    "MODEL_ONLY": "Used only inside the model (DAX, relationships, RLS, sort-by...) — not shown in this report",
    "UNUSED": "No reference found in the model or in this report",
}

DAX_CONSUMER_LABELS = {
    "measure": "Measure",
    "dynamic_format_string": "Dynamic format string",
    "calculated_column": "Calculated column",
    "calculated_table": "Calculated table",
    "field_parameter": "Field parameter",
    "calculation_item": "Calculation item",
    "rls_filter": "RLS row filter",
    "relationship": "Relationship key",
    "sort_by_column": "Sort-by column",
    "hierarchy_level": "Hierarchy level",
    "group_by": "Group-by column",
}

# Query roles that place a column on an axis/grouping (not an aggregated value)
_GROUPING_ROLES = {"Category", "Rows", "Columns", "Series", "Legend", "Axis", "X", "Breakdown", "Group",
                   "Details", "Location", "Latitude", "Longitude"}

LIMITATIONS = [
    "Other reports connected to the same semantic model are not visible: MODEL_ONLY / UNUSED objects may be used there.",
    "References built from strings at runtime (e.g. SELECTEDMEASURENAME comparisons, dynamic titles that "
    "embed names in text) cannot be resolved structurally.",
    "External tools (Analyze in Excel, paginated reports, XMLA queries) are not covered.",
    "Duplicate detection compares normalized expressions; logically equivalent but differently written DAX is not detected.",
]


def _node(kind: str, *parts: str) -> str:
    return kind + "::" + "::".join(parts)


class ReferenceAnalyzer:
    def __init__(self, tmdl_dir: str, report_dir: Optional[Path], tables: List[dict],
                 relationships: List[dict], measures: List[dict]):
        self.tmdl_dir = Path(tmdl_dir)
        self.report_dir = report_dir
        self.tables = tables or []
        self.relationships = relationships or []
        self.measures = measures or []
        self.catalog = DaxCatalog.from_tables(self.tables)
        self.analyzer = DaxAnalyzer(self.catalog)
        self.tables_by_name = {t["name"]: t for t in self.tables}
        self.auto_date_tables = {t["name"] for t in self.tables if t.get("is_auto_date")}

        self.graph = nx.DiGraph()
        self.consumers: Dict[str, List[dict]] = defaultdict(list)  # object node -> consumer records
        self.unresolved: List[dict] = []
        self.broken_report_refs: List[dict] = []
        self.extra_antipatterns: List[dict] = []
        self.calc_column_analysis: Dict[Tuple[str, str], Any] = {}

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _table(self, name: str) -> str:
        return self.catalog.table(name or "") or name or ""

    def _object_node(self, kind: str, table: str, name: str) -> Optional[str]:
        table = self._table(table)
        if kind == "measure":
            hit = self.catalog.measures.get((name or "").lower())
            return _node("measure", hit[1]) if hit else None
        if kind == "column":
            col = self.catalog.columns.get(table, {}).get((name or "").lower())
            return _node("column", table, col) if col else None
        return None

    def _ensure(self, node: str, **attrs) -> None:
        if node not in self.graph:
            self.graph.add_node(node, **attrs)
        else:
            self.graph.nodes[node].update({k: v for k, v in attrs.items() if v is not None})

    def _link(self, consumer: str, target: str, record: dict) -> None:
        self.graph.add_edge(consumer, target, consumer_type=record["consumer_type"])
        self.consumers[target].append(record)

    def _dax(self, consumer_node: str, consumer_type: str, label: str, expression: str, home: str,
             object_type: str, table: str, object_name: str) -> Any:
        if not (expression or "").strip():
            return None
        result = self.analyzer.analyze(expression, home)
        for ref in result.references:
            if ref.kind in ("measure", "column"):
                target = _node("measure", ref.name) if ref.kind == "measure" else _node("column", ref.table, ref.name)
                if target == consumer_node:
                    continue
                self._link(consumer_node, target, {"consumer_type": consumer_type, "consumer": label,
                                                   "contexts": ref.contexts, "function": ref.function})
            elif ref.kind == "unresolved" and len(self.unresolved) < 300:
                self.unresolved.append({"consumer_type": consumer_type, "consumer": label, "reference": ref.name,
                                        "table": ref.table})
        for ap in result.antipatterns:
            if object_type != "measure":
                self.extra_antipatterns.append({"object_type": object_type, "table": table,
                                                "object": object_name, **ap})
        return result

    # ------------------------------------------------------------------
    # build
    # ------------------------------------------------------------------
    def build(self) -> Dict[str, Any]:
        for t in self.tables:
            for c in t.get("columns", []):
                self._ensure(_node("column", t["name"], c["name"]), type="column", table=t["name"], name=c["name"])
        for m in self.measures:
            self._ensure(_node("measure", m["name"]), type="measure", table=m["table"], name=m["name"])

        self._measures()
        self._model_dax()
        self._structure()
        report = self._report()

        status = self._status()
        metrics = self._graph_metrics()
        blast = self._blast_radius()
        duplicates = self._duplicates()
        cc_review = self._calculated_column_review()
        antipatterns = self._antipattern_summary()

        measures_out = self._measure_records(status, metrics, blast)
        columns_out = self._column_records(status, blast)

        summary = self._summary(measures_out, columns_out, report, metrics, duplicates, antipatterns, cc_review)
        return {
            "analysis_type": "structural",
            "summary": summary,
            "status_labels": STATUS_LABELS,
            "measures": measures_out,
            "columns": columns_out,
            "report": {
                "files_read": report["files_read"],
                "consumers_by_type": report["consumers_by_type"],
                "pages": list(report["pages"].values()),
                "bookmarks": len(report["bookmarks"]),
                "broken_references": self._broken_summary(),
            },
            "graph_metrics": metrics,
            "blast_radius_top": sorted(
                ({"object_type": self.graph.nodes[n]["type"], "table": self.graph.nodes[n].get("table", ""),
                  "name": self.graph.nodes[n].get("name", ""), **b} for n, b in blast.items() if b["visuals"]),
                key=lambda x: (-x["visuals"], -x["pages"]))[:30],
            "duplicates": duplicates,
            "antipatterns": antipatterns,
            "calculated_column_review": cc_review,
            "unresolved_references": self.unresolved,
            "limitations": LIMITATIONS,
        }

    # ------------------------------------------------------------------
    def _measures(self) -> None:
        for m in self.measures:
            node = _node("measure", m["name"])
            label = f"[{m['name']}]"
            for dep in m.get("dependencies", []):
                target = _node("measure", dep)
                if target in self.graph:
                    self._link(node, target, {"consumer_type": "measure", "consumer": label, "contexts": []})
            for ref in m.get("column_references", []):
                self._link(node, _node("column", ref["table"], ref["column"]),
                           {"consumer_type": "measure", "consumer": label, "contexts": ref.get("contexts", [])})
            for name in m.get("unresolved_references", []):
                if len(self.unresolved) < 300:
                    self.unresolved.append({"consumer_type": "measure", "consumer": label, "reference": name, "table": ""})
            if m.get("format_string_expression"):
                self._dax(node, "dynamic_format_string", f"{label} format string", m["format_string_expression"],
                          m["table"], "measure", m["table"], m["name"])

    def _model_dax(self) -> None:
        for t in self.tables:
            name = t["name"]
            if name in self.auto_date_tables:
                continue
            for c in t.get("columns", []):
                if c.get("column_kind") == "CALCULATED" and c.get("expression"):
                    node = _node("column", name, c["name"])
                    res = self._dax(node, "calculated_column", f"'{name}'[{c['name']}]", c["expression"], name,
                                    "calculated_column", name, c["name"])
                    self.calc_column_analysis[(name, c["name"])] = res
            consumer_type = "field_parameter" if t.get("field_parameter") else "calculated_table"
            for p in t.get("partitions", []):
                if p.get("kind") == "calculated":
                    node = _node("table", name)
                    self._ensure(node, type=consumer_type, table=name, name=name)
                    self._dax(node, consumer_type, f"'{name}' ({DAX_CONSUMER_LABELS[consumer_type].lower()})",
                              p.get("expression", ""), name, consumer_type, name, name)
            group = t.get("calculation_group")
            for item in (group or {}).get("items", []):
                node = _node("calcitem", name, item["name"])
                self._ensure(node, type="calculation_item", table=name, name=item["name"])
                label = f"'{name}' item {item['name']}"
                self._dax(node, "calculation_item", label, item.get("expression", ""), name,
                          "calculation_item", name, item["name"])
                self._dax(node, "calculation_item", label + " format string",
                          item.get("format_string_expression") or "", name, "calculation_item", name, item["name"])

        msp = ModelStructureParser(str(self.tmdl_dir), self.tables)
        model_doc = msp._read("model.tmdl")
        model_node = model_doc.first("model") if model_doc else None
        for role_node in msp._objects("roles", "role", model_node):
            role = msp._role(role_node)
            for perm in role["table_permissions"]:
                if not perm["has_row_filter"]:
                    continue
                table = self._table(perm["table"])
                node = _node("role", role["name"], table)
                self._ensure(node, type="rls_filter", table=table, name=role["name"])
                self._dax(node, "rls_filter", f"Role {role['name']} on '{table}'", perm["filter_expression"], table,
                          "rls_filter", table, role["name"])

    def _structure(self) -> None:
        for i, rel in enumerate(self.relationships):
            ft, tt = self._table(rel.get("from_table", "")), self._table(rel.get("to_table", ""))
            if {ft, tt} & self.auto_date_tables:
                continue
            node = _node("relationship", str(i))
            label = f"'{ft}'[{rel.get('from_column')}] → '{tt}'[{rel.get('to_column')}]" + \
                    ("" if rel.get("is_active", True) else " (inactive)")
            self._ensure(node, type="relationship", name=label)
            for t, c in ((ft, rel.get("from_column", "")), (tt, rel.get("to_column", ""))):
                target = self._object_node("column", t, c)
                if target:
                    self._link(node, target, {"consumer_type": "relationship", "consumer": label, "contexts": []})

        for t in self.tables:
            name = t["name"]
            if name in self.auto_date_tables:
                continue
            for c in t.get("columns", []):
                src = _node("column", name, c["name"])
                if c.get("sortByColumn"):
                    target = self._object_node("column", name, unquote_name(c["sortByColumn"]))
                    if target:
                        self._link(src, target, {"consumer_type": "sort_by_column",
                                                 "consumer": f"Sort order of '{name}'[{c['name']}]", "contexts": []})
                for g in c.get("group_by_columns", []) or []:
                    target = self._object_node("column", name, unquote_name(g))
                    if target:
                        self._link(src, target, {"consumer_type": "group_by",
                                                 "consumer": f"Group-by of '{name}'[{c['name']}]", "contexts": []})
            for h in t.get("hierarchies", []) or []:
                node = _node("hierarchy", name, h["name"])
                self._ensure(node, type="hierarchy", table=name, name=h["name"])
                for lvl in h.get("levels", []):
                    target = self._object_node("column", name, lvl.get("column", ""))
                    if target:
                        self._link(node, target, {"consumer_type": "hierarchy_level",
                                                  "consumer": f"Hierarchy {h['name']} / {lvl['name']}", "contexts": []})

    def _report(self) -> Dict[str, Any]:
        levels = {}
        for t in self.tables:
            for h in t.get("hierarchies", []) or []:
                for lvl in h.get("levels", []):
                    levels[(t["name"].lower(), h["name"].lower(), lvl["name"].lower())] = lvl.get("column")

        extractor = ReportReferenceExtractor(
            self.report_dir or Path("__missing__"),
            resolve_table=self._table,
            hierarchy_column=lambda t, h, l: levels.get((t.lower(), h.lower(), l.lower())),
        )
        report = extractor.extract()
        for c in report["consumers"]:
            if c["consumer_type"] in NON_USAGE_CONSUMERS:
                continue
            target = self._object_node(c["object_type"], c["table"], c["name"])
            if target is None:
                if c["object_type"] != "hierarchy_level":
                    self.broken_report_refs.append(c)
                continue
            if c["bookmark"]:
                node, ntype = _node("bookmark", c["bookmark"]), "bookmark"
            elif c["visual_id"]:
                node, ntype = _node("visual", c["page_id"], c["visual_id"]), "visual"
            elif c["page_id"]:
                node, ntype = _node("page", c["page_id"]), "page"
            else:
                node, ntype = "report", "report"
            self._ensure(node, type=ntype, page_id=c["page_id"], page_name=c["page_name"],
                         name=c["visual_title"] or c["visual_type"] or c["bookmark"] or c["page_name"])
            visual = f"{c['visual_type']} '{c['visual_title']}'" if c["visual_title"] else c["visual_type"]
            self._link(node, target, {
                "consumer_type": c["consumer_type"], "consumer": c["bookmark"] or visual or c["page_name"] or "Report",
                "page": c["page_name"], "page_type": c["page_type"], "visual": visual, "role": c["role"],
                "contexts": [],
            })
        return report

    def _broken_summary(self) -> List[dict]:
        """Report fields that do not exist in the model, grouped by field."""
        groups: Dict[Tuple[str, str, str], dict] = {}
        for c in self.broken_report_refs:
            g = groups.setdefault((c["object_type"], c["table"], c["name"]), {
                "object_type": c["object_type"], "table": c["table"], "name": c["name"],
                "occurrences": 0, "consumer_types": Counter(), "pages": set(), "bookmarks": set()})
            g["occurrences"] += 1
            g["consumer_types"][c["consumer_type"]] += 1
            if c["page_name"]:
                g["pages"].add(c["page_name"])
            if c["bookmark"]:
                g["bookmarks"].add(c["bookmark"])
        out = [dict(g, consumer_types=dict(g["consumer_types"]), pages=sorted(g["pages"]),
                    bookmarks=len(g["bookmarks"])) for g in groups.values()]
        return sorted(out, key=lambda g: -g["occurrences"])

    # ------------------------------------------------------------------
    # status, metrics
    # ------------------------------------------------------------------
    def _is_report_node(self, node: str) -> bool:
        return self.graph.nodes[node].get("type") in REPORT_NODE_TYPES

    def _status(self) -> Dict[str, str]:
        reaches_report: Set[str] = set()
        for node in self.graph.nodes:
            if self._is_report_node(node):
                reaches_report |= nx.descendants(self.graph, node)
        status = {}
        for node, data in self.graph.nodes(data=True):
            if data.get("type") not in ("measure", "column"):
                continue
            preds = list(self.graph.predecessors(node))
            if any(self._is_report_node(p) for p in preds):
                status[node] = "REPORT"
            elif node in reaches_report:
                status[node] = "INDIRECT"
            elif preds:
                status[node] = "MODEL_ONLY"
            else:
                status[node] = "UNUSED"
        self._reaches_report = reaches_report
        return status

    def _measure_graph(self) -> nx.DiGraph:
        g = nx.DiGraph()
        g.add_nodes_from(n for n, d in self.graph.nodes(data=True) if d.get("type") == "measure")
        g.add_edges_from((u, v) for u, v in self.graph.edges if u in g and v in g)
        return g

    def _graph_metrics(self) -> Dict[str, Any]:
        gm = self._measure_graph()
        name = lambda n: self.graph.nodes[n].get("name", n)
        cycles = [[name(n) for n in cyc] for cyc in itertools.islice(nx.simple_cycles(gm), 50)]
        self._in_cycle = {n for comp in nx.strongly_connected_components(gm) if len(comp) > 1 for n in comp} | \
                         {n for n in gm if gm.has_edge(n, n)}

        cond = nx.condensation(gm)
        depth: Dict[int, int] = {}
        for c in reversed(list(nx.topological_sort(cond))):
            depth[c] = 1 + max((depth[s] for s in cond.successors(c)), default=-1)
        self._depth = {n: depth[cond.graph["mapping"][n]] for n in gm}
        longest = nx.dag_longest_path(cond) if cond.number_of_nodes() else []
        chain = [name(sorted(cond.nodes[c]["members"])[0]) for c in longest]

        betweenness = nx.betweenness_centrality(gm) if gm.number_of_nodes() > 2 else {}
        self._betweenness = betweenness
        bridges = [
            {"name": name(n), "table": self.graph.nodes[n].get("table", ""), "betweenness": round(b, 4),
             "depends_on": gm.out_degree(n), "used_by": gm.in_degree(n)}
            for n, b in sorted(betweenness.items(), key=lambda x: -x[1]) if b > 0
        ][:20]
        return {
            "max_chain_depth": max(self._depth.values(), default=0),
            "longest_chain": chain,
            "cycles": cycles,
            "cycle_count": len(cycles),
            "measures_in_cycles": sorted(name(n) for n in self._in_cycle),
            "bridge_measures": bridges,
            "depth_distribution": dict(sorted(Counter(self._depth.values()).items())),
        }

    def _blast_radius(self) -> Dict[str, Dict[str, int]]:
        out = {}
        for node, data in self.graph.nodes(data=True):
            if data.get("type") not in ("measure", "column"):
                continue
            anc = nx.ancestors(self.graph, node)
            visuals = [a for a in anc if self.graph.nodes[a].get("type") == "visual"]
            pages = {self.graph.nodes[a].get("page_id") for a in anc
                     if self.graph.nodes[a].get("type") in ("visual", "page")}
            out[node] = {
                "visuals": len(visuals),
                "pages": len(pages - {"", None}),
                "bookmarks": sum(1 for a in anc if self.graph.nodes[a].get("type") == "bookmark"),
                "measures": sum(1 for a in anc if self.graph.nodes[a].get("type") == "measure"),
                "report_filters": sum(1 for a in anc if self.graph.nodes[a].get("type") in ("page", "report")),
            }
        return out

    # ------------------------------------------------------------------
    def _duplicates(self) -> Dict[str, Any]:
        exact, shape = defaultdict(list), defaultdict(list)
        for m in self.measures:
            if m.get("is_stub") or m.get("token_count", 0) < 3:
                continue
            exact[m["fingerprint"]].append(m)
            if m.get("token_count", 0) >= 8:
                shape[m["shape_fingerprint"]].append(m)
        fmt = lambda ms: [{"name": m["name"], "table": m["table"]} for m in ms]
        identical = [{"measures": fmt(ms), "expression": ms[0]["expression"][:300]}
                     for ms in exact.values() if len(ms) > 1]
        same_shape = []
        for ms in shape.values():
            if len(ms) > 1 and len({m["fingerprint"] for m in ms}) > 1:
                same_shape.append({"measures": fmt(ms), "example": ms[0]["expression"][:300]})
        identical.sort(key=lambda g: -len(g["measures"]))
        same_shape.sort(key=lambda g: -len(g["measures"]))
        return {
            "identical_groups": identical,
            "identical_measure_count": sum(len(g["measures"]) for g in identical),
            "same_structure_groups": same_shape,
            "same_structure_measure_count": sum(len(g["measures"]) for g in same_shape),
            "method": "Normalized token stream (case, whitespace, comments and VAR names ignored). "
                      "'Same structure' also ignores string and number literals.",
        }

    def _calculated_column_review(self) -> List[dict]:
        review = []
        for (table, column), res in self.calc_column_analysis.items():
            if res is None:
                continue
            t = self.tables_by_name.get(table, {})
            node = _node("column", table, column)
            funcs = set(res.functions)
            other_tables = {r.table for r in res.references if r.kind in ("column", "table") and r.table != table}
            uses_measures = any(r.kind == "measure" for r in res.references)
            aggregating = funcs & (AGGREGATIONS | AGG_ITERATORS | CONTEXT_TRANSITION | {"FILTER", "SUMMARIZE"})
            m_sourced = any(p.get("kind") == "m" for p in t.get("partitions", []))
            if m_sourced and not other_tables and not uses_measures and not aggregating \
                    and not (funcs & RELATED_FUNCS):
                review.append({"code": "CC001", "table": table, "column": column, "severity": "INFO",
                               "finding": "Row-level logic on the same table only: can be computed in Power Query "
                                          "(better compression, no recalculation after refresh).",
                               "functions": sorted(funcs)})
                continue
            if aggregating or uses_measures:
                slicing = [c for c in self.consumers.get(node, [])
                           if c["consumer_type"] in ("slicer", "page_filter", "report_filter", "visual_filter",
                                                     "drillthrough_filter", "relationship", "sort_by_column",
                                                     "hierarchy_level", "group_by", "rls_filter", "visual_sort")
                           or (c["consumer_type"] == "visual_field" and c.get("role") in _GROUPING_ROLES)]
                if not slicing:
                    review.append({"code": "CC002", "table": table, "column": column, "severity": "WARNING",
                                   "finding": "Aggregates or uses context transition and is never used to slice, "
                                              "filter or relate: a measure is usually the better choice.",
                                   "functions": sorted(funcs)})
        return review

    def _antipattern_summary(self) -> Dict[str, Any]:
        items = []
        for m in self.measures:
            for ap in m.get("antipattern_analysis", {}).get("antipatterns", []):
                items.append({"object_type": "measure", "table": m["table"], "object": m["name"], **ap})
        items.extend(self.extra_antipatterns)
        by_code = Counter(i["code"] for i in items)
        return {
            "catalog": {code: {"name": s["name"], "severity": s["severity"], "fix": s["fix"]}
                        for code, s in ANTIPATTERNS.items()},
            "by_code": dict(sorted(by_code.items())),
            "by_severity": dict(Counter(i["severity"] for i in items)),
            "objects_affected": len({(i["object_type"], i["table"], i["object"]) for i in items}),
            "items": items,
        }

    # ------------------------------------------------------------------
    # output records
    # ------------------------------------------------------------------
    def _consumer_summary(self, node: str) -> Tuple[Dict[str, int], Dict[str, int], int, List[dict]]:
        recs = self.consumers.get(node, [])
        by_type = Counter(r["consumer_type"] for r in recs)
        contexts = Counter(ctx for r in recs for ctx in r.get("contexts", []))
        report_count = sum(1 for p in self.graph.predecessors(node) if self._is_report_node(p))
        return dict(by_type), dict(contexts), report_count, recs[:40]

    def _measure_records(self, status, metrics, blast) -> List[dict]:
        out = []
        for m in self.measures:
            node = _node("measure", m["name"])
            by_type, contexts, report_count, sample = self._consumer_summary(node)
            anc_types = {self.graph.nodes[a].get("type") for a in nx.ancestors(self.graph, node)}
            dead_chain = status[node] == "MODEL_ONLY" and anc_types <= {"measure"}
            m.update({
                "usage_status": status[node],
                "consumers_by_type": by_type,
                "report_consumer_count": report_count,
                "blast_radius": blast[node],
                "betweenness": round(self._betweenness.get(node, 0.0), 4),
                "in_cycle": node in self._in_cycle,
                "dependency_depth": self._depth.get(node, m.get("dependency_depth", 0)),
                "only_used_by_unused_chain": dead_chain,
            })
            out.append({
                "name": m["name"], "table": m["table"], "status": status[node], "is_hidden": m.get("is_hidden", False),
                "consumers_by_type": by_type, "used_as_dependency_in": contexts,
                "report_consumer_count": report_count, "blast_radius": blast[node],
                "dependency_depth": m["dependency_depth"], "betweenness": m["betweenness"],
                "in_cycle": m["in_cycle"], "only_used_by_unused_chain": dead_chain,
                "consumers": sample,
            })
        return out

    def _column_records(self, status, blast) -> List[dict]:
        out = []
        for t in self.tables:
            if t["name"] in self.auto_date_tables:
                continue
            for c in t.get("columns", []):
                node = _node("column", t["name"], c["name"])
                by_type, contexts, report_count, sample = self._consumer_summary(node)
                out.append({
                    "table": t["name"], "column": c["name"], "column_kind": c.get("column_kind", "DATA"),
                    "is_hidden": c.get("is_hidden", False), "table_kind": t.get("table_kind", ""),
                    "status": status[node], "consumers_by_type": by_type, "dax_contexts": contexts,
                    "report_consumer_count": report_count, "blast_radius": blast[node], "consumers": sample,
                })
        return out

    def _summary(self, measures, columns, report, metrics, duplicates, antipatterns, cc_review) -> Dict[str, Any]:
        mstatus = Counter(m["status"] for m in measures)
        cstatus = Counter(c["status"] for c in columns)
        ctx = Counter()
        for c in columns:
            for k, v in c["dax_contexts"].items():
                ctx[k] += v
        return {
            "measures": len(measures),
            "measures_by_status": {s: mstatus.get(s, 0) for s in STATUS_LABELS},
            "measures_only_used_by_unused_chain": sum(1 for m in measures if m["only_used_by_unused_chain"]),
            "columns": len(columns),
            "columns_by_status": {s: cstatus.get(s, 0) for s in STATUS_LABELS},
            "column_reference_contexts": dict(ctx.most_common()),
            "report_consumers_by_type": report["consumers_by_type"],
            "report_files_read": report["files_read"],
            "broken_report_references": len(self.broken_report_refs),
            "broken_report_fields": len({(c["object_type"], c["table"], c["name"]) for c in self.broken_report_refs}),
            "unresolved_dax_references": len(self.unresolved),
            "max_chain_depth": metrics["max_chain_depth"],
            "cycles": metrics["cycle_count"],
            "bridge_measures": len(metrics["bridge_measures"]),
            "identical_duplicate_groups": len(duplicates["identical_groups"]),
            "same_structure_groups": len(duplicates["same_structure_groups"]),
            "antipatterns_by_code": antipatterns["by_code"],
            "calculated_column_review": dict(Counter(r["code"] for r in cc_review)),
        }


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# PUBLIC API
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def parse_references(
    tmdl_dir: str,
    report_dir: Optional[Path],
    tables: List[dict],
    relationships: List[dict],
    measures: List[dict],
    output_dir: Optional[str] = None,
    return_graph: bool = False,
) -> Any:
    """Build references.json and refresh measures.json / unused_measures.json with usage status.

    With ``return_graph=True`` returns ``(references, graph)``; the graph has edges consumer -> object.
    """
    analyzer = ReferenceAnalyzer(tmdl_dir, report_dir, tables, relationships, measures)
    references = analyzer.build()

    usage_status = {m["name"]: m["usage_status"] for m in measures}
    has_report = bool(references["report"]["files_read"].get("visuals"))
    coverage = {
        "measure_dependencies": True,
        "visual_fields": has_report,
        "tooltip_fields": has_report,
        "conditional_formatting": has_report,
        "filters_and_bookmarks": has_report,
        "rls_expressions": True,
        "calculated_tables": True,
        "calculation_items": True,
        "field_parameters": True,
        "dynamic_dax_patterns": False,
    }
    unused, analysis = analyze_unused_measures(
        measures, usage_status=usage_status, coverage=coverage, limitations=LIMITATIONS,
        scope_note="Structural reference analysis: DAX of the whole model plus every field reference in this report "
                   "(visuals, filters, bookmarks, tooltips, drillthrough, conditional formatting).",
    )
    analysis["usage_status_counts"] = references["summary"]["measures_by_status"]
    analysis["only_used_by_unused_chain"] = [m["name"] for m in measures if m.get("only_used_by_unused_chain")]

    if output_dir:
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        with open(out / "references.json", "w", encoding="utf-8") as f:
            json.dump(references, f, indent=2, ensure_ascii=False)
        with open(out / "measures.json", "w", encoding="utf-8") as f:
            json.dump(measures, f, indent=2, ensure_ascii=False)
        write_unused_measures(out, analysis, unused)

    if return_graph:
        return references, analyzer.graph
    return references
