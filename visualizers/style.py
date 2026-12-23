"""Shared visual identity for all charts (palette, labels, HTML export)."""

import html
import json
from pathlib import Path
from typing import Optional

from parsers.parse_tables import AUTO_DATE_PREFIXES, is_auto_date_table  # noqa: F401

INK = "#1f2937"
MUTED = "#6b7280"
GRID = "#e5e7eb"
ACCENT = "#2563eb"
RISK = "#dc2626"
WARN = "#d97706"

TABLE_TYPES = {
    "FACT": ("Fact", "#2563eb"),
    "DIMENSION": ("Dimension", "#0d9488"),
    "BRIDGE": ("Bridge", "#d97706"),
    "CALCULATION": ("Measure / calculation", "#7c3aed"),
    "PARAMETER": ("Parameter", "#94a3b8"),
    "AUTO_DATE": ("Auto date/time", "#e11d48"),
    "OTHER": ("Unclassified", "#cbd5e1"),
}

MEASURE_ROLES = {
    "FOUNDATION": ("Foundation", "#1d4ed8"),
    "BASE": ("Base", "#0d9488"),
    "INTERMEDIATE": ("Intermediate", "#d97706"),
    "LEAF": ("Leaf", "#94a3b8"),
}

DATA_TYPES = {
    "string": ("Text", "#2563eb"),
    "int64": ("Whole number", "#0d9488"),
    "double": ("Decimal", "#14b8a6"),
    "decimal": ("Fixed decimal", "#5eead4"),
    "dateTime": ("Date/time", "#d97706"),
    "boolean": ("True/false", "#7c3aed"),
    "binary": ("Binary", "#e11d48"),
}


def short_table_name(name: str, limit: int = 28) -> str:
    """Compact label; auto date tables keep only the first GUID block."""
    for prefix in AUTO_DATE_PREFIXES:
        if name.startswith(prefix):
            return f"{prefix.rstrip('_')} ({name[len(prefix):len(prefix) + 8]})"
    return name if len(name) <= limit else name[: limit - 1] + "…"


def save_plotly_html(fig, output_file: str, title: str, subtitle: str = "") -> str:
    """Write a Plotly figure as a self-contained interactive HTML page (plotly.js embedded, works offline)."""
    path = Path(output_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.update_layout(template="plotly_white", font={"family": "sans-serif", "color": INK})
    fig.write_html(path, include_plotlyjs=True, full_html=True, config={"displaylogo": False})
    header = f"<h2 style='font-family:sans-serif;color:{INK};margin:12px 20px 0'>{html.escape(title)}</h2>"
    if subtitle:
        header += f"<p style='font-family:sans-serif;color:{MUTED};margin:4px 20px 0'>{html.escape(subtitle)}</p>"
    content = path.read_text(encoding="utf-8")
    path.write_text(content.replace("<body>", f"<body>{header}", 1), encoding="utf-8")
    return str(path)


def load_json(path: Optional[str], default):
    """Read a JSON file, or return ``default`` when no path is given or the file is missing."""
    if path and Path(path).exists():
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default
