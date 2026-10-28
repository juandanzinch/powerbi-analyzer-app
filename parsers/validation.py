#!/usr/bin/env python3
"""
Post-parse validation layer.

Detects silent parser failures by comparing parsed output counts
against the raw input (TMDL file count / sizes).  Returns a
structured ParseValidation that downstream consumers (ScoringEngine,
app.py) can inspect to decide whether to trust the analysis.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List


# ── Severity constants ──────────────────────────────────────────────
SEV_CRITICAL = "CRITICAL"  # Data is almost certainly wrong
SEV_WARNING  = "WARNING"   # Data may be incomplete
SEV_INFO     = "INFO"      # Non-blocking observation


@dataclass
class ValidationIssue:
    """A single validation finding."""
    severity: str
    code: str
    message: str

    def to_dict(self) -> Dict[str, str]:
        return {"severity": self.severity, "code": self.code, "message": self.message}


@dataclass
class ParseValidation:
    """Aggregated validation result for one analysis run."""
    is_reliable: bool = True
    issues: List[ValidationIssue] = field(default_factory=list)
    tmdl_file_count: int = 0
    tmdl_total_bytes: int = 0

    # ── convenience properties ──────────────────────────────────────
    @property
    def critical_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == SEV_CRITICAL)

    @property
    def warning_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == SEV_WARNING)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_reliable": self.is_reliable,
            "tmdl_file_count": self.tmdl_file_count,
            "tmdl_total_bytes": self.tmdl_total_bytes,
            "issues": [i.to_dict() for i in self.issues],
            "critical_count": self.critical_count,
            "warning_count": self.warning_count,
        }


# ── Public API ──────────────────────────────────────────────────────

def validate_parse_results(
    tmdl_dir: Path,
    tables: List[Dict[str, Any]],
    relationships: List[Dict[str, Any]],
    measures: List[Dict[str, Any]],
    pages: List[Dict[str, Any]],
) -> ParseValidation:
    """
    Run all post-parse checks and return a single ParseValidation.

    Parameters
    ----------
    tmdl_dir : Path
        The SemanticModel/definition directory that was parsed.
    tables, relationships, measures, pages :
        The lists returned by the respective parsers.
    """
    v = ParseValidation()

    # ── 1. Measure the raw input ────────────────────────────────────
    tables_subdir = tmdl_dir / "tables"
    if tables_subdir.is_dir():
        tmdl_files = list(tables_subdir.glob("*.tmdl"))
        v.tmdl_file_count = len(tmdl_files)
        v.tmdl_total_bytes = sum(f.stat().st_size for f in tmdl_files)
    else:
        # Also count top-level tmdl files (model.tmdl, relationships.tmdl, etc.)
        tmdl_files = list(tmdl_dir.glob("*.tmdl"))
        v.tmdl_file_count = len(tmdl_files)
        v.tmdl_total_bytes = sum(f.stat().st_size for f in tmdl_files)

    # ── 2. V-001 : TMDL files found but zero tables parsed ─────────
    if v.tmdl_file_count > 0 and len(tables) == 0:
        v.issues.append(ValidationIssue(
            severity=SEV_CRITICAL,
            code="V-001",
            message=(
                f"{v.tmdl_file_count} TMDL file(s) found "
                f"({v.tmdl_total_bytes:,} bytes) but the parser "
                f"returned 0 tables.  The TMDL format may have changed "
                f"or the regex patterns failed silently."
            ),
        ))
        v.is_reliable = False

    # ── 3. V-002 : Tables exist but zero total columns ─────────────
    if tables:
        total_cols = sum(t.get("column_count", 0) for t in tables)
        if total_cols == 0:
            v.issues.append(ValidationIssue(
                severity=SEV_CRITICAL,
                code="V-002",
                message=(
                    f"{len(tables)} table(s) were parsed but none "
                    f"contain columns.  Column extraction likely failed."
                ),
            ))
            v.is_reliable = False

    # ── 4. V-003 : Multiple tables but zero relationships ──────────
    if len(tables) > 1 and len(relationships) == 0:
        v.issues.append(ValidationIssue(
            severity=SEV_WARNING,
            code="V-003",
            message=(
                f"{len(tables)} tables found but 0 relationships.  "
                f"If the model is intentionally denormalized this is "
                f"expected; otherwise the relationship parser may "
                f"have missed the relationships.tmdl file."
            ),
        ))

    # ── 5. V-004 : Large input but very few measures ───────────────
    #    Heuristic: > 500 KB of TMDL with 0 measures is suspicious.
    if v.tmdl_total_bytes > 500_000 and len(measures) == 0:
        v.issues.append(ValidationIssue(
            severity=SEV_WARNING,
            code="V-004",
            message=(
                f"TMDL input is {v.tmdl_total_bytes:,} bytes but "
                f"0 measures were parsed.  Verify the model "
                f"actually has no measures, or check for parse errors."
            ),
        ))

    # ── 6. V-005 : Tables parsed but column_count key missing ──────
    tables_missing_cols_key = [
        t.get("name", "?") for t in tables
        if "column_count" not in t
    ]
    if tables_missing_cols_key:
        v.issues.append(ValidationIssue(
            severity=SEV_WARNING,
            code="V-005",
            message=(
                f"{len(tables_missing_cols_key)} table(s) lack the "
                f"'column_count' key, suggesting a parse_tables "
                f"contract change: {tables_missing_cols_key[:5]}."
            ),
        ))

    # ── 7. V-006 : Parse ratio sanity ──────────────────────────────
    #    If we have TMDL files in tables/ subdir, the number of
    #    parsed tables should be close to the number of TMDL files.
    if tables_subdir.is_dir() and v.tmdl_file_count > 0 and tables:
        ratio = len(tables) / v.tmdl_file_count
        if ratio < 0.5:
            v.issues.append(ValidationIssue(
                severity=SEV_WARNING,
                code="V-006",
                message=(
                    f"Only {len(tables)}/{v.tmdl_file_count} TMDL "
                    f"files produced a parsed table (ratio {ratio:.0%}).  "
                    f"Some files may have been silently skipped."
                ),
            ))

    return v
