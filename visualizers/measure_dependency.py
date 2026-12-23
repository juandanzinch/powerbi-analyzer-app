#!/usr/bin/env python3
"""
Measure reference network.

Instead of asserting a strict dependency DAG, the graph quantifies how often
each measure is referenced and by which measures:
  - node weight = total times the measure is referenced across the model
  - edge weight = occurrences of the referenced measure in the referencing expression
Outputs an interactive HTML page: measures, the tables they use and the columns they reference.
"""

import json
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Tuple

from . import style
from .network_html import render_network_html

_SEVERITY_ORDER = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}
_OTHER_ROLE = ("Unclassified", "#cbd5e1")
_TABLE_COLOR = "#334155"
_COLUMN_COLOR = "#c026d3"
_CONTAINMENT_COLOR = "#cbd5e1"


class MeasureReferenceBuilder:
    def __init__(self, measures_json: str):
        with open(measures_json, "r", encoding="utf-8") as f:
            self.measures: List[Dict[str, Any]] = [m for m in json.load(f) if m.get("name")]
        self.by_name = {m["name"]: m for m in self.measures}
        self.edges = self._build_edges()
        self.referenced_by: Dict[str, List[str]] = defaultdict(list)
        self.times_referenced: Counter = Counter()
        self.references: Counter = Counter()
        for (src, dst), weight in self.edges.items():
            self.referenced_by[dst].append(src)
            self.times_referenced[dst] += weight
            self.references[src] += 1
        self.table_uses, self.column_uses, self.measure_tables, self.measure_columns = self._resource_uses()

    def _resource_uses(self) -> Tuple[Counter, Counter, List[Tuple[str, str]], List[Tuple[str, Tuple[str, str], int]]]:
        """Tables and columns each measure references (a measure counts once per table or column)."""
        table_uses: Counter = Counter()
        column_uses: Counter = Counter()
        measure_tables: List[Tuple[str, str]] = []
        measure_columns: List[Tuple[str, Tuple[str, str], int]] = []
        for m in self.measures:
            name = m["name"]
            columns = {(r["table"], r["column"]): max(1, len(r.get("contexts") or []))
                       for r in m.get("column_references") or []}
            tables = set(m.get("table_references") or []) | {t for t, _ in columns}
            for t in sorted(tables):
                table_uses[t] += 1
                measure_tables.append((name, t))
            for key, weight in columns.items():
                column_uses[key] += 1
                measure_columns.append((name, key, weight))
        return table_uses, column_uses, measure_tables, measure_columns

    def _build_edges(self) -> Dict[tuple, int]:
        edges: Dict[tuple, int] = {}
        for m in self.measures:
            occurrences = m.get("dependency_occurrences") or {}
            for dep in m.get("dependencies") or []:
                if dep in self.by_name and dep != m["name"]:
                    edges[(m["name"], dep)] = max(1, occurrences.get(dep, 1))
        return edges

    @staticmethod
    def role(m: Dict[str, Any]) -> str:
        role = (m.get("architectural_role") or "").upper()
        return role if role in style.MEASURE_ROLES else "OTHER"

    @staticmethod
    def role_style(role: str):
        return style.MEASURE_ROLES.get(role, _OTHER_ROLE)

    @staticmethod
    def _antipatterns(m: Dict[str, Any]) -> List[Dict[str, Any]]:
        return (m.get("antipattern_analysis") or {}).get("antipatterns") or []

    def _highest_severity(self, m: Dict[str, Any]) -> str:
        found = [a.get("severity", "") for a in self._antipatterns(m)]
        return max(found, key=lambda s: _SEVERITY_ORDER.get(s, 0), default="")

    def statistics(self) -> Dict[str, Any]:
        connected = set(self.referenced_by) | set(self.references)
        top = self.times_referenced.most_common(1)
        return {
            "total_measures": len(self.measures),
            "reference_edges": len(self.edges),
            "total_reference_uses": sum(self.edges.values()),
            "referenced_measures": len(self.referenced_by),
            "referenced_tables": len(self.table_uses),
            "referenced_columns": len(self.column_uses),
            "isolated_measures": len(self.measures) - len(connected),
            "most_referenced": {"name": top[0][0], "times": top[0][1]} if top else None,
            "high_severity_measures": sum(1 for m in self.measures if self._highest_severity(m) == "HIGH"),
        }

    # ------------------------------------------------------------ interactive
    def create_interactive_graph(self, output_file: str) -> str:
        ids: Dict[tuple, int] = {("measure", m["name"]): i for i, m in enumerate(self.measures)}
        for t in sorted(self.table_uses):
            ids[("table", t)] = len(ids)
        for t, c in sorted(self.column_uses):
            ids[("column", t, c)] = len(ids)

        role_counts = Counter(self.role(m) for m in self.measures)
        tables_by_measure = Counter(n for n, _ in self.measure_tables)
        columns_by_measure = Counter(n for n, _, _ in self.measure_columns)
        columns_by_table = Counter(t for t, _ in self.column_uses)
        resource_refs = set(tables_by_measure) | set(columns_by_measure)

        nodes = []
        for m in self.measures:
            name = m["name"]
            role = self.role(m)
            label, color = self.role_style(role)
            severity = self._highest_severity(m)
            times = self.times_referenced.get(name, 0)
            by = len(self.referenced_by.get(name, []))
            patterns = sorted({a.get("name", "") for a in self._antipatterns(m)})
            nodes.append({
                "id": ids[("measure", name)],
                "label": name,
                "fullName": name,
                "kind": "measure",
                "group": role,
                "groupLabel": label,
                "value": max(1, times),
                "color": {"background": color, "border": style.RISK if severity == "HIGH" else "#ffffff",
                          "highlight": {"background": color, "border": style.INK}},
                "borderWidth": 3 if severity == "HIGH" else 1.2,
                "title": f"{name}\nReferenced {times}× by {by} measures · references {self.references.get(name, 0)}",
                "meta": [
                    ["Table", m.get("table", "—")],
                    ["Display folder", m.get("display_folder") or "—"],
                    ["Role", label],
                    ["Times referenced", times],
                    ["Referenced by", f"{by} measures"],
                    ["References", f"{self.references.get(name, 0)} measures"],
                    ["Tables referenced", tables_by_measure[name]],
                    ["Columns referenced", columns_by_measure[name]],
                    ["Dependency depth", m.get("dependency_depth", "—")],
                    ["Complexity score", m.get("complexity_score", "—")],
                    ["Expression length", m.get("expression_length", "—")],
                    ["Anti-patterns", ", ".join(patterns) if patterns else "None"],
                ],
                "isolated": name not in self.referenced_by and name not in self.references
                and name not in resource_refs,
            })

        for t, uses in self.table_uses.items():
            nodes.append({
                "id": ids[("table", t)],
                "label": style.short_table_name(t, 26),
                "fullName": t,
                "kind": "table",
                "group": "TABLE",
                "groupLabel": "Table",
                "value": max(1, uses),
                "shape": "box",
                "color": {"background": _TABLE_COLOR, "border": "#ffffff",
                          "highlight": {"background": _TABLE_COLOR, "border": style.INK}},
                "title": f"{t}\nTable · used by {uses} measures",
                "meta": [["Used by", f"{uses} measures"], ["Columns referenced", columns_by_table[t]]],
                "isolated": False,
            })

        for (t, c), uses in self.column_uses.items():
            nodes.append({
                "id": ids[("column", t, c)],
                "label": c,
                "fullName": f"{t}[{c}]",
                "kind": "column",
                "group": "COLUMN",
                "groupLabel": "Column",
                "value": max(1, uses),
                "shape": "diamond",
                "color": {"background": _COLUMN_COLOR, "border": "#ffffff",
                          "highlight": {"background": _COLUMN_COLOR, "border": style.INK}},
                "title": f"{t}[{c}]\nColumn · used by {uses} measures",
                "meta": [["Table", t], ["Used by", f"{uses} measures"]],
                "isolated": False,
            })

        edges: List[Dict[str, Any]] = []

        def add_edge(src: tuple, dst: tuple, **fields: Any) -> None:
            edges.append({"id": len(edges), "from": ids[src], "to": ids[dst], **fields})

        for (src, dst), weight in self.edges.items():
            add_edge(("measure", src), ("measure", dst), value=weight,
                     title=f"{src} → {dst}\nReferenced {weight}×",
                     color={"color": "rgba(100,116,139,0.35)", "highlight": style.ACCENT, "hover": style.ACCENT},
                     detail=f"{weight}×")
        for name, t in self.measure_tables:
            add_edge(("measure", name), ("table", t), width=1.2, title=f"{name} uses table {t}",
                     color={"color": _TABLE_COLOR, "highlight": _TABLE_COLOR, "hover": _TABLE_COLOR},
                     detail="uses table")
        for name, (t, c), weight in self.measure_columns:
            add_edge(("measure", name), ("column", t, c), value=weight, title=f"{name} uses {t}[{c}]",
                     color={"color": _COLUMN_COLOR, "highlight": _COLUMN_COLOR, "hover": _COLUMN_COLOR},
                     detail="uses column")
        for t, c in self.column_uses:
            add_edge(("column", t, c), ("table", t), width=1, dashes=True,
                     arrows={"to": {"enabled": False}},
                     title=f"{t}[{c}] belongs to {t}",
                     color={"color": _CONTAINMENT_COLOR, "highlight": "#94a3b8", "hover": "#94a3b8"},
                     detail="belongs to")

        s = self.statistics()
        stats = [
            ["Measures", s["total_measures"]],
            ["Reference links", s["reference_edges"]],
            ["Reference uses", s["total_reference_uses"]],
            ["Tables referenced", s["referenced_tables"]],
            ["Columns referenced", s["referenced_columns"]],
            ["Isolated measures", s["isolated_measures"]],
            ["HIGH anti-patterns", s["high_severity_measures"]],
        ]
        legend = [
            {"group": key, "label": label, "color": color, "count": role_counts[key]}
            for key, (label, color) in list(style.MEASURE_ROLES.items()) + [("OTHER", _OTHER_ROLE)]
            if role_counts.get(key)
        ]
        legend += [
            {"group": "TABLE", "label": "Table", "color": _TABLE_COLOR, "count": len(self.table_uses)},
            {"group": "COLUMN", "label": "Column", "color": _COLUMN_COLOR, "count": len(self.column_uses)},
        ]
        selectors = {
            "types": [{"kind": "measure", "label": "Medidas"}, {"kind": "table", "label": "Tablas"},
                      {"kind": "column", "label": "Columnas"}],
            "elements": sorted(
                ({"id": n["id"], "kind": n["kind"], "label": n["fullName"]} for n in nodes),
                key=lambda e: e["label"].lower()),
        }
        edge_legend = [
            {"label": "Measure → measure (width = occurrences)", "color": "#64748b"},
            {"label": "Measure → table", "color": _TABLE_COLOR},
            {"label": "Measure → column", "color": _COLUMN_COLOR},
            {"label": "Column belongs to table", "color": _CONTAINMENT_COLOR, "dashes": True},
            {"label": "Node border: HIGH anti-pattern", "color": style.RISK},
        ]
        return render_network_html(
            output_file,
            title="Semantic model · Measure reference network",
            subtitle="Measures (circles), tables (boxes) and columns (diamonds). Node size = times referenced. "
                     "Arrows show what each measure uses (A → B means A references B).",
            nodes=nodes,
            edges=edges,
            legend=legend,
            edge_legend=edge_legend,
            stats=stats,
            labels={"incoming": "Referenced by", "outgoing": "References", "isolated": "Show isolated measures"},
            selectors=selectors,
            options={
                "edges": {"smooth": {"enabled": False}, "arrows": {"to": {"enabled": True, "scaleFactor": 0.4}}},
                "physics": {"forceAtlas2Based": {"springLength": 90, "gravitationalConstant": -55},
                            "stabilization": {"iterations": 300}},
            },
        )


def create_measure_dependency_dag(measures_json: str, output_html: str) -> Dict[str, Any]:
    """Create the interactive measure, table and column reference graph and return its statistics."""
    builder = MeasureReferenceBuilder(measures_json)
    return {"html": builder.create_interactive_graph(output_html), "statistics": builder.statistics()}
