#!/usr/bin/env python3
"""
Relationship graph - tables as nodes, relationships as edges.

Edges follow Power BI filter propagation (one side -> many side). Styling flags
performance/ambiguity risks: bidirectional filters, many-to-many and inactive
relationships. Outputs a static PNG and an interactive HTML page.
"""

import json
import math
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import networkx as nx

from . import style
from .network_html import render_network_html

import matplotlib.pyplot as plt  # noqa: E402  (backend set by style)
from matplotlib.lines import Line2D  # noqa: E402

EDGE_NORMAL = "#94a3b8"
_CARD_SYMBOL = {"one": "1", "many": "*"}


def _load(path: Optional[str], default):
    if path and Path(path).exists():
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default


class RelationshipGraphBuilder:
    def __init__(self, tables_json: str, relationships_json: str, classifications_json: Optional[str] = None):
        self.tables: Dict[str, Dict[str, Any]] = {t["name"]: t for t in _load(tables_json, [])}
        self.relationships: List[Dict[str, Any]] = [
            r for r in _load(relationships_json, [])
            if r.get("from_table") in self.tables and r.get("to_table") in self.tables
        ]
        cls_data = _load(classifications_json, {})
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

    # ----------------------------------------------------------------- static
    @staticmethod
    def _packed_layout(graph: nx.Graph) -> Dict[str, Tuple[float, float]]:
        """Kamada-Kawai per connected component, shelf-packed largest first."""
        comps = sorted(nx.connected_components(graph), key=len, reverse=True)
        boxes = []
        for comp in comps:
            if len(comp) == 1:
                local = {next(iter(comp)): (0.0, 0.0)}
            elif len(comp) == 2:
                a, b = sorted(comp)
                local = {a: (0.0, 0.5), b: (1.0, 0.5)}
            else:
                local = nx.kamada_kawai_layout(graph.subgraph(comp))
            size = max(1.0, math.sqrt(len(comp)))
            xs = [p[0] for p in local.values()]
            ys = [p[1] for p in local.values()]
            span = max(max(xs) - min(xs), max(ys) - min(ys), 1e-9)
            local = {n: ((x - min(xs)) / span * size, (y - min(ys)) / span * size) for n, (x, y) in local.items()}
            width = max(p[0] for p in local.values())
            height = max(p[1] for p in local.values())
            boxes.append((local, width, height))

        max_width = max(boxes[0][1], math.sqrt(sum(max(b[1], b[2], 1.0) ** 2 for b in boxes)) * 1.4)
        pos: Dict[str, Tuple[float, float]] = {}
        x, y, row_h, gap = 0.0, 0.0, 0.0, 0.8
        for local, width, height in boxes:
            if x > 0 and x + width > max_width:
                x, y, row_h = 0.0, y - row_h - gap, 0.0
            for n, (lx, ly) in local.items():
                pos[n] = (x + lx, y - ly)
            x += width + gap
            row_h = max(row_h, height, 0.4)
        return pos

    def create_static_graph(self, output_file: str) -> str:
        style.apply_style()
        connected = [n for n in self.tables if self.degree.get(n)]
        graph = nx.Graph()
        graph.add_nodes_from(connected)
        graph.add_edges_from((e["source"], e["target"]) for e in self.edges)

        stats = self.statistics()
        subtitle = (f"{stats['relationships']} relationships across {len(connected)} tables · arrows follow filter "
                    "propagation (one → many) · node size = column count")

        if not connected:
            fig, ax = plt.subplots(figsize=(16, 4))
            style.add_header(fig, "Relationship graph", subtitle)
            ax.text(0.5, 0.5, "No relationships defined in the model", ha="center", va="center", color=style.MUTED)
            ax.axis("off")
            return style.save(fig, output_file)

        pos = self._packed_layout(graph)
        xs = [p[0] for p in pos.values()]
        ys = [p[1] for p in pos.values()]
        aspect = (max(ys) - min(ys) + 1) / (max(xs) - min(xs) + 1)
        axes_h = min(11.0, max(4.5, 15 * aspect))
        fig, ax = plt.subplots(figsize=(16, axes_h + 1.9))
        h = fig.get_figheight()
        fig.subplots_adjust(top=1 - 1.3 / h, bottom=0.45 / h, left=0.01, right=0.99)
        style.add_header(fig, "Relationship graph", subtitle)

        nodelist = list(graph.nodes)
        sizes = {n: min(1500, 180 + 28 * self.tables[n].get("column_count", 0)) for n in nodelist}
        draw_graph = nx.DiGraph()
        draw_graph.add_nodes_from(nodelist)

        pair_seen: Counter = Counter()
        for e in self.edges:
            pair = tuple(sorted((e["source"], e["target"])))
            rad = 0.08 + 0.14 * pair_seen[pair]
            pair_seen[pair] += 1
            nx.draw_networkx_edges(
                draw_graph, pos, edgelist=[(e["source"], e["target"])], ax=ax,
                nodelist=nodelist, node_size=[sizes[n] for n in nodelist],
                edge_color=e["color"], width=2.0 if e["color"] != EDGE_NORMAL else 1.3,
                style="dashed" if not e["active"] else "solid",
                arrows=True, arrowstyle="<|-|>" if e["both"] else "-|>", arrowsize=11,
                connectionstyle=f"arc3,rad={rad}", alpha=0.9,
            )

        for ttype, (_label, color) in style.TABLE_TYPES.items():
            members = [n for n in nodelist if self.table_type(n) == ttype]
            if members:
                nx.draw_networkx_nodes(
                    draw_graph, pos, nodelist=members, node_size=[sizes[n] for n in members],
                    node_color=color, node_shape="D" if ttype == "FACT" else "o",
                    edgecolors="white", linewidths=1.2, ax=ax,
                )

        for n in nodelist:
            ax.annotate(
                style.short_table_name(n, 24), pos[n], xytext=(0, -(math.sqrt(sizes[n]) / 2 + 3)),
                textcoords="offset points", ha="center", va="top", fontsize=7.2, color=style.INK,
                bbox={"boxstyle": "round,pad=0.15", "fc": "white", "ec": "none", "alpha": 0.8},
            )

        present = {self.table_type(n) for n in nodelist}
        handles = [
            Line2D([], [], marker="D" if key == "FACT" else "o", linestyle="", markersize=8,
                   markerfacecolor=color, markeredgecolor="white", label=label)
            for key, (label, color) in style.TABLE_TYPES.items() if key in present
        ]
        handles += [
            Line2D([], [], color=EDGE_NORMAL, lw=1.5, label="Single direction"),
            Line2D([], [], color=style.RISK, lw=2, label="Bidirectional filter"),
            Line2D([], [], color=style.WARN, lw=2, label="Many-to-many"),
            Line2D([], [], color=EDGE_NORMAL, lw=1.5, ls="--", label="Inactive"),
        ]
        fig.legend(handles=handles, loc="upper right", bbox_to_anchor=(0.99, 1 - 0.12 / h), fontsize=8,
                   ncol=math.ceil(len(handles) / 2))
        ax.margins(0.04)
        ax.axis("off")
        style.add_footer(
            fig,
            f"{stats['isolated_tables']} isolated tables omitted (available in the interactive graph) · "
            f"{stats['bidirectional']} bidirectional · {stats['many_to_many']} many-to-many · "
            f"{stats['inactive']} inactive · {stats['auto_date_tables']} auto date/time tables",
        )
        return style.save(fig, output_file)


def create_relationship_graph(
    tables_json: str,
    relationships_json: str,
    output_png: str,
    output_html: Optional[str] = None,
    classifications_json: Optional[str] = None,
) -> Dict[str, Any]:
    """Create the static (PNG) and, optionally, interactive (HTML) relationship graph."""
    builder = RelationshipGraphBuilder(tables_json, relationships_json, classifications_json)
    results: Dict[str, Any] = {"png": builder.create_static_graph(output_png)}
    if output_html:
        results["html"] = builder.create_interactive_graph(output_html)
    results["statistics"] = builder.statistics()
    return results
