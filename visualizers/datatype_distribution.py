#!/usr/bin/env python3
"""
Data type distribution - column data types at model and table level.

Top: 100% stacked bar with the model-wide mix. Bottom: absolute composition of
the widest tables. Text-heavy, wide tables are the usual drivers of VertiPaq
dictionary size.
"""

import json
from collections import Counter
from typing import Any, Dict, List, Optional

import numpy as np

from . import style

import matplotlib.pyplot as plt  # noqa: E402  (backend set by style)
from matplotlib.patches import Patch  # noqa: E402

_OTHER = ("Other", "#cbd5e1")
_NOT_DECLARED = ("Not declared in TMDL", "#94a3b8")


class DatatypeDistributionBuilder:
    def __init__(self, tables_json: str):
        with open(tables_json, "r", encoding="utf-8") as f:
            self.tables: List[Dict[str, Any]] = json.load(f)

    @staticmethod
    def _type_key(column: Dict[str, Any]) -> str:
        dtype = column.get("dataType") or ""
        if dtype == "unknown":
            return dtype
        return dtype if dtype in style.DATA_TYPES else "other"

    @staticmethod
    def _type_style(key: str):
        if key == "unknown":
            return _NOT_DECLARED
        return style.DATA_TYPES.get(key, _OTHER)

    def _distribution(self) -> Counter:
        return Counter(self._type_key(c) for t in self.tables for c in t.get("columns") or [])

    def get_statistics(self) -> Dict[str, Any]:
        dist = self._distribution()
        total = sum(dist.values())
        top = dist.most_common(1)
        return {
            "total_columns": total,
            "unique_datatypes": len(dist),
            "most_common_type": self._type_style(top[0][0])[0] if top else None,
            "most_common_count": top[0][1] if top else 0,
            "distribution": {self._type_style(k)[0]: v for k, v in dist.most_common()},
            "calculated_columns": sum(1 for t in self.tables for c in t.get("columns") or [] if c.get("is_calculated")),
        }

    def create_visualization(self, output_file: str, top_n: int = 20) -> Optional[str]:
        dist = self._distribution()
        total = sum(dist.values())
        if not total:
            return None
        style.apply_style()

        keys = [k for k, _ in dist.most_common()]
        tables = sorted((t for t in self.tables if t.get("columns")), key=lambda t: len(t["columns"]), reverse=True)
        tables = tables[:top_n]

        fig = plt.figure(figsize=(16, 3.4 + 0.34 * len(tables)))
        h = fig.get_figheight()
        grid = fig.add_gridspec(2, 1, height_ratios=[0.55, 0.34 * len(tables)],
                                hspace=1.5 / (1.7 + 0.34 * len(tables)),
                                left=0.2, right=0.97, top=1 - 1.2 / h, bottom=0.5 / h)
        ax_mix = fig.add_subplot(grid[0])
        ax_tab = fig.add_subplot(grid[1])

        left = 0.0
        for k in keys:
            share = dist[k] / total
            label, color = self._type_style(k)
            ax_mix.barh(0, share, left=left, color=color, height=0.8, edgecolor="white")
            if share >= 0.05:
                ax_mix.text(left + share / 2, 0, f"{label}\n{share:.0%}", ha="center", va="center",
                            fontsize=8, color="white", fontweight="bold")
            left += share
        ax_mix.set_xlim(0, 1)
        ax_mix.axis("off")
        ax_mix.set_title(f"Model mix · {total} columns", pad=6)

        y = np.arange(len(tables))[::-1]
        lefts = np.zeros(len(tables))
        for k in keys:
            values = np.array([sum(self._type_key(c) == k for c in t["columns"]) for t in tables])
            ax_tab.barh(y, values, left=lefts, color=self._type_style(k)[1], height=0.68, edgecolor="white",
                        linewidth=0.6)
            lefts += values
        for yi, t in zip(y, tables):
            calc = sum(1 for c in t["columns"] if c.get("is_calculated"))
            text_share = sum(c.get("dataType") == "string" for c in t["columns"]) / len(t["columns"])
            suffix = f" · {calc} calculated" if calc else ""
            ax_tab.text(len(t["columns"]), yi, f"  {len(t['columns'])} · {text_share:.0%} text{suffix}",
                        va="center", fontsize=7.5, color=style.MUTED)
        ax_tab.set_yticks(y)
        ax_tab.set_yticklabels([style.short_table_name(t.get("name", ""), 34) for t in tables], fontsize=8,
                               color=style.INK)
        ax_tab.tick_params(axis="y", length=0)
        ax_tab.set_xlim(0, max(lefts) * 1.3)
        ax_tab.grid(axis="x")
        ax_tab.set_axisbelow(True)
        ax_tab.set_xlabel("Columns")
        ax_tab.set_title(f"Composition of the {len(tables)} widest tables", pad=6)
        ax_mix.legend(
            handles=[Patch(color=self._type_style(k)[1], label=f"{self._type_style(k)[0]} ({dist[k]})") for k in keys],
            loc="lower right", bbox_to_anchor=(1, 1.02), fontsize=8, ncol=len(keys),
        )

        stats = self.get_statistics()
        style.add_header(
            fig,
            "Column data types",
            f"{total} columns across {len(self.tables)} tables · {stats['calculated_columns']} calculated columns. "
            "Text columns and wide tables drive dictionary size and refresh cost.",
        )
        return style.save(fig, output_file)


def create_datatype_distribution(tables_json: str, output_file: str) -> Dict[str, Any]:
    """Create the column data type chart (PNG) and return its statistics."""
    builder = DatatypeDistributionBuilder(tables_json)
    return {"png": builder.create_visualization(output_file), "statistics": builder.get_statistics()}
