#!/usr/bin/env python3
"""
Relationship graph - tables as nodes, relationships as edges.

Edges follow Power BI filter propagation (one side -> many side). Styling flags
performance/ambiguity risks: bidirectional filters, many-to-many and inactive
relationships. Outputs an interactive HTML page.
"""

from collections import Counter
from typing import Any, Dict, List, Optional

from . import style
from .network_html import render_network_html

EDGE_NORMAL = "#94a3b8"
_CARD_SYMBOL = {"one": "1", "many": "*"}


class RelationshipGraphBuilder:
    def __init__(self, tables_json: str, relationships_json: str, classifications_json: Optional[str] = None):
        self.tables: Dict[str, Dict[str, Any]] = {t["name"]: t for t in style.load_json(tables_json, [])}
        self.relationships: List[Dict[str, Any]] = [
            r for r in style.load_json(relationships_json, [])
            if r.get("from_table") in self.tables and r.get("to_table") in self.tables
        ]
        cls_data = style.load_json(classifications_json, {})
        self.classification = {
            c.get("table_name"): c for c in cls_data.get("table_classifications", [])
        }
        self.schema_type = cls_data.get("relationship_analysis", {}).get("schema_type", "")
        self.edges = [self._edge_info(r) for r in self.relationships]
        self.degree: Counter = Counter()
        for e in self.edges:
            self.degree[e["source"]] += 1
            self.degree[e["target"]] += 1

    # ------------------------------------------------------------------ model
    def table_type(self, name: str) -> str:
        if style.is_auto_date_table(name):
            return "AUTO_DATE"
        cls = self.classification.get(name, {}).get("classification", "")
        return cls if cls in style.TABLE_TYPES else "OTHER"

    @staticmethod
    def _edge_info(rel: Dict[str, Any]) -> Dict[str, Any]:
        # The "to" side filters the "from" side (one -> many for Many-to-One)
        from_card = (rel.get("from_cardinality") or "many").lower()
        to_card = (rel.get("to_cardinality") or "one").lower()
        both = (rel.get("cross_filter_direction") or "").lower() == "both"
        many_to_many = from_card == "many" and to_card == "many"
        active = rel.get("is_active", True) is not False
        color = style.RISK if both else style.WARN if many_to_many else EDGE_NORMAL
        card = f"{_CARD_SYMBOL.get(to_card, '?')}:{_CARD_SYMBOL.get(from_card, '?')}"
        return {
            "source": rel["to_table"],
            "target": rel["from_table"],
            "card": card,
            "both": both,
            "many_to_many": many_to_many,
            "active": active,
            "color": color,
            "tooltip": (
                f"{rel['to_table']}[{rel.get('to_column', '')}] → {rel['from_table']}[{rel.get('from_column', '')}]\n"
                f"{rel.get('cardinality', card)} · {'Bidirectional' if both else 'Single'} filter · "
                f"{'Active' if active else 'Inactive'}"
            ),
        }

    def _table_meta(self, name: str) -> List[List[Any]]:
        t = self.tables[name]
        cls = self.classification.get(name, {})
        part = (t.get("partitions") or [{}])[0]
        meta: List[List[Any]] = [["Type", style.TABLE_TYPES[self.table_type(name)][0]]]
        if cls.get("confidence") is not None:
            meta.append(["Classification confidence", f"{cls['confidence']:.0%}"])
            method = cls.get("classification_method", "heuristic")
            meta.append(["Classified by", "\U0001f916 AI" if method == "ai" else "\U0001f4d0 Rules"])
            if method == "ai" and cls.get("ai_reasoning"):
                meta.append(["AI reasoning", cls["ai_reasoning"]])
        meta += [
            ["Columns", t.get("column_count", 0)],
            ["Calculated columns", t.get("calculated_column_count", 0)],
            ["Hidden columns", t.get("hidden_column_count", 0)],
            ["Measures", t.get("measure_count", 0)],
            ["Relationships", self.degree.get(name, 0)],
            ["Storage mode", part.get("mode") or "—"],
            ["Source", part.get("source_type") or t.get("table_kind") or "—"],
        ]
        return meta

    def statistics(self) -> Dict[str, Any]:
        return {
            "tables": len(self.tables),
            "relationships": len(self.edges),
            "inactive": sum(not e["active"] for e in self.edges),
            "bidirectional": sum(e["both"] for e in self.edges),
            "many_to_many": sum(e["many_to_many"] for e in self.edges),
            "isolated_tables": sum(1 for n in self.tables if not self.degree.get(n)),
            "auto_date_tables": sum(1 for n in self.tables if style.is_auto_date_table(n)),
        }

    # ------------------------------------------------------------ interactive
    def create_interactive_graph(self, output_file: str) -> str:
        ids = {name: i for i, name in enumerate(sorted(self.tables))}
        type_counts = Counter(self.table_type(n) for n in self.tables)

        nodes = []
        for name, idx in ids.items():
            ttype = self.table_type(name)
            label, color = style.TABLE_TYPES[ttype]
            t = self.tables[name]
            nodes.append({
                "id": idx,
                "label": style.short_table_name(name),
                "fullName": name,
                "group": ttype,
                "groupLabel": label,
                "value": max(1, t.get("column_count", 0)),
                "color": {"background": color, "border": "#ffffff",
                          "highlight": {"background": color, "border": style.INK}},
                "title": (
                    f"{name}\n{label} · {t.get('column_count', 0)} columns · {t.get('measure_count', 0)} measures"
                    + ("\nClassified by: " + ("\U0001f916 AI" if self.classification.get(name, {}).get("classification_method") == "ai" else "\U0001f4d0 Rules")
                       if self.classification.get(name) else "")
                ),
                "meta": self._table_meta(name),
                "isolated": not self.degree.get(name),
                "shape": "diamond" if ttype == "FACT" else "dot",
            })

        pair_seen: Counter = Counter()
        edges = []
        for i, e in enumerate(self.edges):
            pair = tuple(sorted((e["source"], e["target"])))
            k = pair_seen[pair]
            pair_seen[pair] += 1
            edge = {
                "id": i,
                "from": ids[e["source"]],
                "to": ids[e["target"]],
                "label": e["card"],
                "title": e["tooltip"],
                "color": {"color": e["color"], "highlight": e["color"], "hover": e["color"]},
                "width": 2.2 if e["color"] != EDGE_NORMAL else 1.4,
                "dashes": not e["active"],
                "arrows": {"to": {"enabled": True, "scaleFactor": 0.6},
                           "from": {"enabled": e["both"], "scaleFactor": 0.6}},
                "detail": e["card"] + (" ⇄" if e["both"] else "") + ("" if e["active"] else " · inactive"),
            }
            if k:
                edge["smooth"] = {"type": "curvedCW", "roundness": 0.2 * k}
            edges.append(edge)

        s = self.statistics()
        stats = [
            ["Tables", s["tables"]],
            ["Relationships", s["relationships"]],
            ["Bidirectional", s["bidirectional"]],
            ["Many-to-many", s["many_to_many"]],
            ["Inactive", s["inactive"]],
            ["Isolated tables", s["isolated_tables"]],
        ]
        legend = [
            {"group": key, "label": label, "color": color, "count": type_counts[key]}
            for key, (label, color) in style.TABLE_TYPES.items() if type_counts.get(key)
        ]
        edge_legend = [
            {"label": "Single direction", "color": EDGE_NORMAL},
            {"label": "Bidirectional filter", "color": style.RISK},
            {"label": "Many-to-many", "color": style.WARN},
            {"label": "Inactive", "color": EDGE_NORMAL, "dashes": True},
        ]
        subtitle = "Arrows follow filter propagation (one → many). Node size = column count."
        if self.schema_type:
            subtitle += f" Detected schema: {self.schema_type.title()}."

        return render_network_html(
            output_file,
            title="Semantic model · Relationship graph",
            subtitle=subtitle,
            nodes=nodes,
            edges=edges,
            legend=legend,
            edge_legend=edge_legend,
            stats=stats,
            labels={"incoming": "Filtered by", "outgoing": "Filters", "isolated": "Show isolated tables"},
            options={"edges": {"smooth": {"type": "dynamic"}},
                     "physics": {"forceAtlas2Based": {"springLength": 170}}},
        )


def create_relationship_graph(
    tables_json: str,
    relationships_json: str,
    output_html: str,
    classifications_json: Optional[str] = None,
) -> Dict[str, Any]:
    """Create the interactive relationship graph (HTML) and return its statistics."""
    builder = RelationshipGraphBuilder(tables_json, relationships_json, classifications_json)
    return {"html": builder.create_interactive_graph(output_html), "statistics": builder.statistics()}
