#!/usr/bin/env python3
"""
Schema distribution - how the model is composed by table role.

Three aligned panels per table type: number of tables, share of columns
(where the model width lives) and classifier confidence (how reliable the
typing is).
"""

import json
from pathlib import Path
from statistics import median
from typing import Any, Dict, List, Optional

import numpy as np

from . import style

import matplotlib.pyplot as plt  # noqa: E402  (backend set by style)


def _load(path: Optional[str], default):
    if path and Path(path).exists():
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default


class SchemaDistributionBuilder:
    def __init__(self, classifications_json: str, tables_json: Optional[str] = None):
        self.classifications: Dict[str, Any] = _load(classifications_json, {})
        self.tables: List[Dict[str, Any]] = _load(tables_json, [])

    def _rows(self) -> List[Dict[str, Any]]:
        """One row per table: type, confidence, columns."""
        by_name = {c.get("table_name"): c for c in self.classifications.get("table_classifications", [])}
        names = [t.get("name", "") for t in self.tables] or list(by_name)
        columns = {t.get("name", ""): t.get("column_count", 0) for t in self.tables}
        rows = []
        for name in names:
            cls = by_name.get(name, {})
            if style.is_auto_date_table(name):
                ttype = "AUTO_DATE"
            else:
                ttype = cls.get("classification") if cls.get("classification") in style.TABLE_TYPES else "OTHER"
            columns_count = columns.get(name, (cls.get("metadata") or {}).get("columns", 0))
            rows.append({"type": ttype, "confidence": cls.get("confidence"), "columns": columns_count})
        return rows

    def get_statistics(self) -> Dict[str, Any]:
        rows = self._rows()
        counts = {key: sum(r["type"] == key for r in rows) for key in style.TABLE_TYPES}
        return {
            "total_tables": len(rows),
            "schema_type": self.classifications.get("relationship_analysis", {}).get("schema_type", ""),
            "distribution": {k: v for k, v in counts.items() if v},
            "average_confidence": self.classifications.get("relationship_analysis", {})
            .get("average_classification_confidence"),
        }

    def create_visualization(self, output_file: str) -> Optional[str]:
        rows = self._rows()
        if not rows:
            return None
        style.apply_style()

        types = [k for k in style.TABLE_TYPES if any(r["type"] == k for r in rows)]
        labels = [style.TABLE_TYPES[k][0] for k in types]
        colors = [style.TABLE_TYPES[k][1] for k in types]
        counts = [sum(r["type"] == k for r in rows) for k in types]
        cols = [sum(r["columns"] for r in rows if r["type"] == k) for k in types]
        total_tables, total_cols = sum(counts), max(1, sum(cols))
        y = np.arange(len(types))[::-1]

        fig, axes = plt.subplots(1, 3, figsize=(16, 2.2 + 0.55 * len(types)), sharey=True,
                                 gridspec_kw={"width_ratios": [1, 1, 1.2]})
        fig.subplots_adjust(left=0.14, right=0.98, top=1 - 1.25 / fig.get_figheight(),
                            bottom=0.55 / fig.get_figheight(), wspace=0.12)

        ax = axes[0]
        ax.barh(y, counts, color=colors, height=0.62)
        for yi, c in zip(y, counts):
            ax.text(c, yi, f"  {c} · {100 * c / total_tables:.0f}%", va="center", fontsize=8.5)
        ax.set_xlim(0, max(counts) * 1.35)
        ax.set_yticks(y)
        ax.set_yticklabels(labels, fontsize=9, color=style.INK)
        ax.set_title("Tables")

        ax = axes[1]
        ax.barh(y, cols, color=colors, height=0.62)
        for yi, c in zip(y, cols):
            ax.text(c, yi, f"  {c} · {100 * c / total_cols:.0f}%", va="center", fontsize=8.5)
        ax.set_xlim(0, max(max(cols), 1) * 1.35)
        ax.set_title("Columns")

        ax = axes[2]
        rng = np.random.default_rng(42)
        for yi, key, color in zip(y, types, colors):
            conf = [r["confidence"] for r in rows if r["type"] == key and r["confidence"] is not None]
            if not conf:
                ax.text(0.02, yi, "not scored by the classifier", va="center", fontsize=8, color=style.MUTED)
                continue
            ax.scatter(conf, yi + rng.uniform(-0.18, 0.18, len(conf)), s=22, color=color, alpha=0.75,
                       edgecolors="white", linewidths=0.5)
            med = median(conf)
            ax.plot([med, med], [yi - 0.3, yi + 0.3], color=style.INK, lw=1.6)
            ax.text(1.02, yi, f"median {med:.0%}", va="center", fontsize=8, color=style.MUTED)
        ax.set_xlim(0, 1.2)
        ax.set_xticks([0, 0.25, 0.5, 0.75, 1])
        ax.set_xticklabels(["0%", "25%", "50%", "75%", "100%"])
        ax.grid(axis="x")
        ax.set_axisbelow(True)
        ax.set_title("Classification confidence")

        for a in axes[:2]:
            a.set_xticks([])
            a.spines["bottom"].set_visible(False)
        for a in axes:
            a.tick_params(axis="y", length=0)

        stats = self.get_statistics()
        schema = f" · detected schema: {stats['schema_type'].title()}" if stats["schema_type"] else ""
        style.add_header(
            fig,
            "Schema distribution",
            f"{total_tables} tables · {sum(cols)} columns by table role{schema}. Auto date/time tables are "
            "created by Power BI and usually add avoidable model size.",
        )
        return style.save(fig, output_file)


def create_schema_distribution(
    classifications_json: str,
    output_file: str,
    tables_json: Optional[str] = None,
) -> Dict[str, Any]:
    """Create the schema distribution chart (PNG) and return its statistics."""
    builder = SchemaDistributionBuilder(classifications_json, tables_json)
    return {"png": builder.create_visualization(output_file), "statistics": builder.get_statistics()}
