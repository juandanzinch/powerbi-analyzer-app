#!/usr/bin/env python3
"""
Schema distribution - how the model is composed by table role.

Three aligned panels per table type: number of tables, share of columns
(where the model width lives) and classifier confidence (how reliable the
typing is).
"""

import random
from statistics import median
from typing import Any, Dict, List, Optional

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from . import style


class SchemaDistributionBuilder:
    def __init__(self, classifications_json: str, tables_json: Optional[str] = None):
        self.classifications: Dict[str, Any] = style.load_json(classifications_json, {})
        self.tables: List[Dict[str, Any]] = style.load_json(tables_json, [])

    def _rows(self) -> List[Dict[str, Any]]:
        """One row per table: name, type, confidence, columns."""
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
            rows.append({"name": name, "type": ttype, "confidence": cls.get("confidence"), "columns": columns_count})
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

        types = [k for k in style.TABLE_TYPES if any(r["type"] == k for r in rows)]
        labels = [style.TABLE_TYPES[k][0] for k in types]
        colors = [style.TABLE_TYPES[k][1] for k in types]
        counts = [sum(r["type"] == k for r in rows) for k in types]
        cols = [sum(r["columns"] for r in rows if r["type"] == k) for k in types]
        total_tables, total_cols = sum(counts), max(1, sum(cols))
        ypos = [len(types) - 1 - i for i in range(len(types))]  # first type on top
        rng = random.Random(42)  # fixed jitter keeps the scatter stable between runs

        fig = make_subplots(
            rows=1, cols=3, shared_yaxes=True, horizontal_spacing=0.03,
            subplot_titles=("Tables", "Columns", "Classification confidence"), column_widths=[1, 1, 1.25],
        )
        fig.add_trace(go.Bar(
            orientation="h", x=counts, y=ypos, marker_color=colors, customdata=labels,
            text=[f"{c} · {100 * c / total_tables:.0f}%" for c in counts], textposition="outside",
            hovertemplate="%{customdata}: %{x} tables<extra></extra>", showlegend=False,
        ), row=1, col=1)
        fig.add_trace(go.Bar(
            orientation="h", x=cols, y=ypos, marker_color=colors, customdata=labels,
            text=[f"{c} · {100 * c / total_cols:.0f}%" for c in cols], textposition="outside",
            hovertemplate="%{customdata}: %{x} columns<extra></extra>", showlegend=False,
        ), row=1, col=2)

        for key, pos, color in zip(types, ypos, colors):
            scored = [r for r in rows if r["type"] == key and r["confidence"] is not None]
            if not scored:
                fig.add_trace(go.Scatter(
                    x=[0.02], y=[pos], mode="text", text=["not scored by the classifier"],
                    textposition="middle right", textfont={"color": style.MUTED}, hoverinfo="skip",
                    showlegend=False,
                ), row=1, col=3)
                continue
            confidences = [r["confidence"] for r in scored]
            fig.add_trace(go.Scatter(
                x=confidences, y=[pos + rng.uniform(-0.18, 0.18) for _ in scored], mode="markers",
                marker={"color": color, "size": 9, "opacity": 0.75, "line": {"color": "white", "width": 0.5}},
                customdata=[r["name"] for r in scored],
                hovertemplate="%{customdata}<br>confidence %{x:.0%}<extra></extra>", showlegend=False,
            ), row=1, col=3)
            med = median(confidences)
            fig.add_trace(go.Scatter(
                x=[med], y=[pos], mode="markers+text", text=[f"median {med:.0%}"], textposition="middle right",
                marker={"symbol": "line-ns", "size": 22, "color": style.INK, "line": {"width": 2}},
                textfont={"color": style.MUTED, "size": 11},
                hovertemplate="median %{x:.0%}<extra></extra>", showlegend=False,
            ), row=1, col=3)

        fig.update_yaxes(tickvals=ypos, ticktext=labels, range=[-0.6, len(types) - 0.4], showgrid=False,
                         zeroline=False, tickfont={"color": style.INK})
        fig.update_xaxes(range=[0, max(max(counts), 1) * 1.35], showgrid=False, row=1, col=1)
        fig.update_xaxes(range=[0, max(max(cols), 1) * 1.35], showgrid=False, row=1, col=2)
        fig.update_xaxes(range=[0, 1.35], tickvals=[0, 0.25, 0.5, 0.75, 1], tickformat=".0%",
                         showgrid=True, gridcolor=style.GRID, row=1, col=3)
        fig.update_yaxes(showticklabels=False, row=1, col=2)
        fig.update_yaxes(showticklabels=False, row=1, col=3)
        fig.update_layout(height=300 + 60 * len(types))

        stats = self.get_statistics()
        schema = f" · detected schema: {stats['schema_type'].title()}" if stats["schema_type"] else ""
        return style.save_plotly_html(
            fig,
            output_file,
            "Schema distribution",
            f"{total_tables} tables · {sum(cols)} columns by table role{schema}. Auto date/time tables are "
            "created by Power BI and usually add avoidable model size.",
        )


def create_schema_distribution(
    classifications_json: str,
    output_file: str,
    tables_json: Optional[str] = None,
) -> Dict[str, Any]:
    """Create the interactive schema distribution chart (HTML) and return its statistics."""
    builder = SchemaDistributionBuilder(classifications_json, tables_json)
    return {"html": builder.create_visualization(output_file), "statistics": builder.get_statistics()}
