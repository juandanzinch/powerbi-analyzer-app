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

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from . import style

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

        keys = [k for k, _ in dist.most_common()]
        tables = sorted((t for t in self.tables if t.get("columns")), key=lambda t: len(t["columns"]), reverse=True)
        tables = tables[:top_n]
        table_labels = []
        for t in tables:
            cols = t["columns"]
            text_share = sum(c.get("dataType") == "string" for c in cols) / len(cols)
            calc = sum(1 for c in cols if c.get("is_calculated"))
            suffix = f" · {calc} calculated" if calc else ""
            table_labels.append(
                f"{style.short_table_name(t.get('name', ''), 34)}  ({len(cols)} cols · {text_share:.0%} text{suffix})"
            )

        fig = make_subplots(
            rows=2, cols=1, row_heights=[0.22, 0.78], vertical_spacing=0.14,
            subplot_titles=(f"Model mix · {total} columns", f"Composition of the {len(tables)} widest tables"),
        )
        for k in keys:
            share = dist[k] / total
            label, color = self._type_style(k)
            fig.add_trace(go.Bar(
                orientation="h", x=[share], y=["Model"], name=f"{label} ({dist[k]})", marker_color=color,
                text=[f"{label}<br>{share:.0%}" if share >= 0.05 else ""], textposition="inside",
                insidetextanchor="middle", textfont={"color": "white"},
                hovertemplate=f"{label}: %{{x:.1%}} ({dist[k]} columns)<extra></extra>",
            ), row=1, col=1)

        for k in keys:
            label, color = self._type_style(k)
            values = [sum(self._type_key(c) == k for c in t["columns"]) for t in tables]
            fig.add_trace(go.Bar(
                orientation="h", x=values, y=table_labels, name=label, marker_color=color, showlegend=False,
                hovertemplate=f"{label}: %{{x}} columns<extra>%{{y}}</extra>",
            ), row=2, col=1)

        fig.update_xaxes(range=[0, 1], tickformat=".0%", showgrid=False, row=1, col=1)
        fig.update_yaxes(showticklabels=False, row=1, col=1)
        fig.update_xaxes(title_text="Columns", showgrid=True, gridcolor=style.GRID, row=2, col=1)
        fig.update_yaxes(autorange="reversed", tickfont={"color": style.INK}, row=2, col=1)
        fig.update_layout(barmode="stack", height=340 + 34 * len(tables), legend={"orientation": "h", "y": 1.12})

        stats = self.get_statistics()
        return style.save_plotly_html(
            fig,
            output_file,
            "Column data types",
            f"{total} columns across {len(self.tables)} tables · {stats['calculated_columns']} calculated columns. "
            "Text columns and wide tables drive dictionary size and refresh cost.",
        )


def create_datatype_distribution(tables_json: str, output_file: str) -> Dict[str, Any]:
    """Create the interactive column data type chart (HTML) and return its statistics."""
    builder = DatatypeDistributionBuilder(tables_json)
    return {"html": builder.create_visualization(output_file), "statistics": builder.get_statistics()}
