"""Key indicators and the executive summary (documentation only, no recommendations)."""

from .executive_report import build_markdown
from .indicators import build_indicators

__all__ = ["build_indicators", "build_markdown"]
