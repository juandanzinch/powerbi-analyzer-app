#!/usr/bin/env python3
"""
Complexity & performance profile heatmap.

Rows are tables, columns are storage/model/DAX metrics that drive memory
footprint and query cost. Cell colour is the percentile rank of the table
within the model (robust to outliers and comparable across metrics); cell text
is the raw value. A composite risk index (mean percentile) ranks the tables.
"""

import json
from pathlib import Path
from statistics import median
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import seaborn as sns

from . import style

import matplotlib.pyplot as plt  # noqa: E402  (backend set by style)

_SEVERITY_WEIGHT = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}
_CMAP = sns.blend_palette(["#f8fafc", "#fde68a", "#f97316", "#b91c1c"], as_cmap=True)


def _load(path: Optional[str], default):
    if path and Path(path).exists():
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default


def _percentile(value: float, values: List[float]) -> float:
    """Mid-rank percentile among tables where the metric applies (value > 0)."""
    if value <= 0:
        return 0.0
    positive = [v for v in values if v > 0]
    below = sum(v < value for v in positive)
    equal = sum(v == value for v in positive)
    return 100.0 * (below + 0.5 * equal) / len(positive)


def _p90(values: List[float]) -> float:
    return float(np.percentile(values, 90)) if values else 0.0


class ComplexityHeatmapBuilder:
    def __init__(
        self,
        tables_json: str,
        measures_json: str,
        classifications_json: str,
        relationships_json: Optional[str] = None,
        column_usage_json: Optional[str] = None,
    ):
        self.tables: List[Dict[str, Any]] = _load(tables_json, [])
        self.measures: List[Dict[str, Any]] = _load(measures_json, [])
        classifications = _load(classifications_json, {})
        self.relationships: List[Dict[str, Any]] = _load(relationships_json, None) or \
            classifications.get("relationship_analysis", {}).get("relationships", [])
        usage = _load(column_usage_json, {})
        self.unused_by_table: Optional[Dict[str, int]] = (
            {u.get("table_name"): u.get("unused_columns", 0) for u in usage.get("table_usage", [])}
            if usage else None
        )

    # --------------------------------------------------------------- metrics
    def _metrics(self) -> Tuple[List[str], List[Tuple[str, Callable[[float], str]]], np.ndarray]:
        rels: Dict[str, List[int]] = {}
        for r in self.relationships:
            risky = int((r.get("cross_filter_direction") or "").lower() == "both"
                        or (r.get("cardinality") or "").lower() == "many-to-many")
            for t in {r.get("from_table"), r.get("to_table")}:
                if t:
                    rels.setdefault(t, [0, 0])
                    rels[t][0] += 1
                    rels[t][1] += risky

        measures_by_table: Dict[str, List[Dict[str, Any]]] = {}
        for m in self.measures:
            measures_by_table.setdefault(m.get("table", ""), []).append(m)

        integer = lambda v: f"{v:.0f}"  # noqa: E731
        columns: List[Tuple[str, Callable[[float], str]]] = [
            ("Columns", integer),
            ("Calculated\ncolumns", integer),
            ("Text column\nshare", lambda v: f"{v:.0f}%"),
        ]
        if self.unused_by_table is not None:
            columns.append(("Unreferenced\ncolumns", integer))
        columns += [
            ("Relationships", integer),
            ("Bidirectional /\nmany-to-many", integer),
            ("Measures", integer),
            ("Median DAX\ncomplexity", lambda v: f"{v:.0f}"),
            ("P90 DAX\ncomplexity", lambda v: f"{v:.0f}"),
            ("Anti-pattern\nscore", integer),
        ]

        names, rows = [], []
        for t in self.tables:
            name = t.get("name", "")
            cols = t.get("columns") or []
            n_cols = t.get("column_count", len(cols))
            text_share = 100.0 * sum(c.get("dataType") == "string" for c in cols) / len(cols) if cols else 0.0
            ms = measures_by_table.get(name, [])
            scores = [float(m.get("complexity_score") or 0) for m in ms]
            anti = sum(
                _SEVERITY_WEIGHT.get(a.get("severity", ""), 0)
                for m in ms for a in (m.get("antipattern_analysis") or {}).get("antipatterns") or []
            )
            rel_count, risky = rels.get(name, [0, 0])
            row = [n_cols, t.get("calculated_column_count", 0), text_share]
            if self.unused_by_table is not None:
                row.append(self.unused_by_table.get(name, 0))
            row += [rel_count, risky, len(ms), median(scores) if scores else 0.0, _p90(scores), anti]
            names.append(name)
            rows.append(row)
        return names, columns, np.array(rows, dtype=float).reshape(len(rows), len(columns))

    def statistics(self) -> Dict[str, Any]:
        scores = [float(m.get("complexity_score") or 0) for m in self.measures]
        all_cols = [c for t in self.tables for c in (t.get("columns") or [])]
        return {
            "tables": len(self.tables),
            "measures": len(self.measures),
            "median_measure_complexity": round(median(scores), 1) if scores else 0,
            "p90_measure_complexity": round(_p90(scores), 1),
            "text_column_share": round(100 * sum(c.get("dataType") == "string" for c in all_cols) / len(all_cols), 1)
            if all_cols else 0,
        }

    # ----------------------------------------------------------------- chart
    def create_visualization(self, output_file: str, top_n: int = 25) -> str:
        style.apply_style()
        names, columns, raw = self._metrics()

        if raw.size == 0:
            fig, ax = plt.subplots(figsize=(10, 3))
            ax.text(0.5, 0.5, "No tables available", ha="center", va="center", color=style.MUTED)
            ax.axis("off")
            return style.save(fig, output_file)

        pct = np.array([[_percentile(v, list(raw[:, j])) for j, v in enumerate(row)] for row in raw])
        risk = pct.mean(axis=1)
        order = [i for i in np.argsort(-risk, kind="stable") if risk[i] > 0][:top_n]
        pct, raw, risk = pct[order], raw[order], risk[order]
        labels = [style.short_table_name(names[i], 34) for i in order]

        fig = plt.figure(figsize=(16, 2.6 + 0.36 * len(order)))
        grid = fig.add_gridspec(1, 2, width_ratios=[len(columns), 2.2], wspace=0.04,
                                left=0.17, right=0.98, top=1 - 1.4 / fig.get_figheight(),
                                bottom=0.9 / fig.get_figheight())
        ax_hm = fig.add_subplot(grid[0])
        ax_risk = fig.add_subplot(grid[1])

        annot = np.array([[fmt(v) if v > 0 else "" for v, (_, fmt) in zip(row, columns)] for row in raw])
        sns.heatmap(
            pct, ax=ax_hm, cmap=_CMAP, vmin=0, vmax=100, annot=annot, fmt="",
            annot_kws={"fontsize": 7.5}, linewidths=1.2, linecolor="white", cbar=False,
            xticklabels=[c for c, _ in columns], yticklabels=labels,
        )
        ax_hm.xaxis.tick_top()
        ax_hm.tick_params(axis="x", length=0, labelsize=8, labelcolor=style.INK)
        ax_hm.tick_params(axis="y", length=0, labelsize=8, labelcolor=style.INK)
        plt.setp(ax_hm.get_xticklabels(), rotation=0)

        y = np.arange(len(order)) + 0.5
        ax_risk.barh(y, risk, height=0.7, color=[_CMAP(r / 100) for r in risk], edgecolor="#e5e7eb")
        for yi, r in zip(y, risk):
            ax_risk.text(r + 1.5, yi, f"{r:.0f}", va="center", fontsize=8, color=style.INK)
        ax_risk.set_ylim(ax_hm.get_ylim())
        ax_risk.set_xlim(0, 115)
        ax_risk.set_yticks([])
        ax_risk.xaxis.tick_top()
        ax_risk.set_xticks([])
        ax_risk.spines[["left", "bottom"]].set_visible(False)
        ax_risk.set_title("Risk index", fontsize=8.5, fontweight="bold", loc="left", pad=16)

        cax = fig.add_axes([0.17, 0.25 / fig.get_figheight(), 0.25, 0.14 / fig.get_figheight()])
        cbar = fig.colorbar(plt.cm.ScalarMappable(cmap=_CMAP, norm=plt.Normalize(0, 100)), cax=cax,
                            orientation="horizontal")
        cbar.set_ticks([0, 25, 50, 75, 100])
        cbar.ax.tick_params(labelsize=7, length=0)
        cbar.outline.set_visible(False)
        fig.text(0.43, 0.32 / fig.get_figheight(),
                 "Colour: percentile rank among tables where the metric applies · text: raw value · "
                 "blank: not applicable", fontsize=7.5, color=style.MUTED, va="center")

        s = self.statistics()
        style.add_header(
            fig,
            "Complexity & performance profile",
            f"Top {len(order)} of {len(names)} tables by risk index (mean percentile across metrics) · "
            f"{s['measures']} measures · median DAX complexity {s['median_measure_complexity']} "
            f"(P90 {s['p90_measure_complexity']}) · text columns {s['text_column_share']}%",
        )
        return style.save(fig, output_file)


def create_complexity_heatmap(
    tables_json: str,
    measures_json: str,
    classifications_json: str,
    output_file: str,
    relationships_json: Optional[str] = None,
    column_usage_json: Optional[str] = None,
) -> str:
    """Create the complexity & performance profile heatmap (PNG)."""
    builder = ComplexityHeatmapBuilder(
        tables_json, measures_json, classifications_json, relationships_json, column_usage_json
    )
    return builder.create_visualization(output_file)
