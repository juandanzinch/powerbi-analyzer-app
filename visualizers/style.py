"""Shared visual identity for all static charts (palette, typography, export)."""

import json
from pathlib import Path
from typing import Optional

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402

from parsers.parse_tables import AUTO_DATE_PREFIXES, is_auto_date_table  # noqa: E402,F401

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


def apply_style() -> None:
    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "font.size": 9,
        "text.color": INK,
        "axes.labelcolor": INK,
        "axes.edgecolor": GRID,
        "axes.titlesize": 11,
        "axes.titleweight": "bold",
        "axes.titlelocation": "left",
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": False,
        "grid.color": GRID,
        "xtick.color": MUTED,
        "ytick.color": MUTED,
        "legend.frameon": False,
        "figure.facecolor": "white",
        "savefig.facecolor": "white",
    })


def add_header(fig, title: str, subtitle: str = "") -> None:
    height = fig.get_figheight()
    fig.text(0.01, 1 - 0.15 / height, title, ha="left", va="top", fontsize=15, fontweight="bold", color=INK)
    if subtitle:
        fig.text(0.01, 1 - 0.5 / height, subtitle, ha="left", va="top", fontsize=9.5, color=MUTED)


def add_footer(fig, text: str) -> None:
    fig.text(0.01, 0.01, text, ha="left", va="bottom", fontsize=8, color=MUTED)


def save(fig, output_file: str) -> str:
    path = Path(output_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=160, bbox_inches="tight")
    plt.close(fig)
    return str(path)


def load_json(path: Optional[str], default):
    """Read a JSON file, or return ``default`` when no path is given or the file is missing."""
    if path and Path(path).exists():
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default
