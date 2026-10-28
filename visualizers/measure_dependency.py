#!/usr/bin/env python3
"""
Measure reference network.

Instead of asserting a strict dependency DAG, the graph quantifies how often
each measure is referenced and by which measures:
  - node weight = total times the measure is referenced across the model
  - edge weight = occurrences of the referenced measure in the referencing expression
Outputs a static PNG (ranking + reference concentration) and an interactive HTML page.
"""

import json
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional

import numpy as np

from . import style
from .network_html import render_network_html

import matplotlib.pyplot as plt  # noqa: E402  (backend set by style)
from matplotlib.lines import Line2D  # noqa: E402

_SEVERITY_ORDER = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}
_OTHER_ROLE = ("Unclassified", "#cbd5e1")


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
            "isolated_measures": len(self.measures) - len(connected),
            "most_referenced": {"name": top[0][0], "times": top[0][1]} if top else None,
            "high_severity_measures": sum(1 for m in self.measures if self._highest_severity(m) == "HIGH"),
        }

    # ------------------------------------------------------------ interactive
    def create_interactive_graph(self, output_file: str) -> str:
        ids = {m["name"]: i for i, m in enumerate(self.measures)}
        role_counts = Counter(self.role(m) for m in self.measures)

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
                "id": ids[name],
                "label": name,
                "fullName": name,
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
                    ["Dependency depth", m.get("dependency_depth", "—")],
                    ["Complexity score", m.get("complexity_score", "—")],
                    ["Expression length", m.get("expression_length", "—")],
                    ["Anti-patterns", ", ".join(patterns) if patterns else "None"],
                ],
                "isolated": name not in self.referenced_by and name not in self.references,
            })

        edges = [
            {
                "id": i,
                "from": ids[src],
                "to": ids[dst],
                "value": weight,
                "title": f"{src} → {dst}\nReferenced {weight}×",
                "color": {"color": "rgba(100,116,139,0.35)", "highlight": style.ACCENT, "hover": style.ACCENT},
                "detail": f"{weight}×",
            }
            for i, ((src, dst), weight) in enumerate(self.edges.items())
        ]

        s = self.statistics()
        stats = [
            ["Measures", s["total_measures"]],
            ["Reference links", s["reference_edges"]],
            ["Reference uses", s["total_reference_uses"]],
            ["Referenced measures", s["referenced_measures"]],
            ["Isolated measures", s["isolated_measures"]],
            ["HIGH anti-patterns", s["high_severity_measures"]],
        ]
        legend = [
            {"group": key, "label": label, "color": color, "count": role_counts[key]}
            for key, (label, color) in list(style.MEASURE_ROLES.items()) + [("OTHER", _OTHER_ROLE)]
            if role_counts.get(key)
        ]
        edge_legend = [
            {"label": "Reference (width = occurrences)", "color": "#64748b"},
            {"label": "Node border: HIGH anti-pattern", "color": style.RISK},
        ]
        return render_network_html(
            output_file,
            title="Semantic model · Measure reference network",
            subtitle="Node size = times referenced across the model. Edge width = occurrences in the referencing "
                     "expression (A → B means A references B).",
            nodes=nodes,
            edges=edges,
            legend=legend,
            edge_legend=edge_legend,
            stats=stats,
            labels={"incoming": "Referenced by", "outgoing": "References", "isolated": "Show isolated measures"},
            options={
                "edges": {"smooth": {"enabled": False}, "arrows": {"to": {"enabled": True, "scaleFactor": 0.4}}},
                "physics": {"forceAtlas2Based": {"springLength": 90, "gravitationalConstant": -55},
                            "stabilization": {"iterations": 300}},
            },
        )

    # ----------------------------------------------------------------- static
    def create_static_chart(self, output_file: str, top_n: int = 20) -> str:
        style.apply_style()
        fig, (ax_bar, ax_sc) = plt.subplots(1, 2, figsize=(16, 8.5), gridspec_kw={"width_ratios": [1.15, 1]})
        fig.subplots_adjust(top=0.86, bottom=0.1, left=0.2, right=0.98, wspace=0.28)
        s = self.statistics()
        style.add_header(
            fig,
            "Measure reference network",
            f"{s['total_measures']} measures · {s['reference_edges']} reference links · "
            f"{s['total_reference_uses']} reference uses · {s['isolated_measures']} measures neither reference "
            "nor are referenced",
        )

        top = self.times_referenced.most_common(top_n)
        if top:
            names = [n for n, _ in top][::-1]
            values = [v for _, v in top][::-1]
            colors = [self.role_style(self.role(self.by_name[n]))[1] for n in names]
            bars = ax_bar.barh(range(len(names)), values, color=colors, height=0.7)
            ax_bar.set_yticks(range(len(names)))
            ax_bar.set_yticklabels([n if len(n) <= 38 else n[:37] + "…" for n in names], fontsize=8, color=style.INK)
            for bar, n in zip(bars, names):
                by = len(self.referenced_by[n])
                ax_bar.text(bar.get_width(), bar.get_y() + bar.get_height() / 2,
                            f"  {int(bar.get_width())}× · by {by} measure{'s' if by != 1 else ''}",
                            va="center", fontsize=7.5, color=style.MUTED)
            ax_bar.set_xlim(0, max(values) * 1.3)
            ax_bar.grid(axis="x")
            ax_bar.set_axisbelow(True)
        else:
            ax_bar.text(0.5, 0.5, "No measure references found", ha="center", va="center", color=style.MUTED)
        ax_bar.set_title(f"Top {len(top)} most referenced measures")
        ax_bar.set_xlabel("Times referenced (total occurrences)")

        present = Counter(self.role(m) for m in self.measures)
        handles = [
            Line2D([], [], marker="s", linestyle="", markersize=8, markerfacecolor=color,
                   markeredgecolor="white", label=label)
            for key, (label, color) in list(style.MEASURE_ROLES.items()) + [("OTHER", _OTHER_ROLE)]
            if present.get(key)
        ]
        ax_bar.legend(handles=handles, loc="lower right", fontsize=8, title="Architectural role", title_fontsize=8)

        # Concentration (Pareto) curve: share of all reference uses covered by the top-k measures
        counts = sorted(self.times_referenced.values(), reverse=True)
        total = sum(counts)
        if total:
            cumulative = np.cumsum(counts) / total * 100
            k = np.arange(1, len(counts) + 1)
            ax_sc.fill_between(k, cumulative, color=style.ACCENT, alpha=0.08)
            ax_sc.plot(k, cumulative, color=style.ACCENT, lw=2)
            for target in (50, 80):
                idx = int(np.searchsorted(cumulative, target))
                ax_sc.axhline(target, color=style.GRID, lw=1, zorder=0)
                ax_sc.plot([k[idx]], [cumulative[idx]], "o", color=style.INK, ms=4)
                ax_sc.annotate(
                    f"{k[idx]} measures ({100 * k[idx] / len(self.measures):.0f}% of all) → "
                    f"{cumulative[idx]:.0f}% of uses",
                    (k[idx], cumulative[idx]), xytext=(10, -14), textcoords="offset points", fontsize=8,
                    color=style.INK,
                )
            ax_sc.set_xlim(1, len(counts))
            ax_sc.set_xscale("log")
        ax_sc.set_ylim(0, 102)
        ax_sc.set_title("Reference concentration")
        ax_sc.set_xlabel("Referenced measures, ranked by times referenced (log)")
        ax_sc.set_ylabel("Cumulative share of reference uses (%)")
        ax_sc.grid(axis="x", alpha=0.6)

        style.add_footer(
            fig,
            "Highly referenced measures are single points of impact: a change or a slow evaluation propagates to "
            "every measure that references them.",
        )
        return style.save(fig, output_file)


def create_measure_dependency_dag(
    measures_json: str,
    output_file: str,
    output_html: Optional[str] = None,
) -> Dict[str, Any]:
    """Create the measure reference visuals (PNG and optional interactive HTML)."""
    builder = MeasureReferenceBuilder(measures_json)
    results: Dict[str, Any] = {"png": builder.create_static_chart(output_file)}
    if output_html:
        results["html"] = builder.create_interactive_graph(output_html)
    results["statistics"] = builder.statistics()
    return results
