#!/usr/bin/env python3
"""
Shared data classes for the scoring framework.

Single source of truth for ``Issue`` and ``DimensionScore``. Both
``scoring/engine.py`` and ``scoring/dimensions/base.py`` import from here
to avoid maintaining two independent definitions of the same contract.
"""

from dataclasses import dataclass
from typing import Any, Dict, List


@dataclass
class Issue:
    """Granular issue with audit trail for CI/CD integration."""
    severity: str           # CRITICAL | WARNING | INFO
    dimension: str          # MODEL | DAX | REPORT | GOVERNANCE
    code: str               # Unique identifier: M001, D003, R005, G002
    message: str            # Human-readable description
    affected: List[str]     # Names of affected tables/measures/pages
    recommendation: str     # Actionable fix

    def __post_init__(self):
        """Validate severity levels."""
        valid_severities = {"CRITICAL", "WARNING", "INFO"}
        if self.severity not in valid_severities:
            raise ValueError(f"Invalid severity: {self.severity}. Must be one of {valid_severities}")

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        return {
            "severity": self.severity,
            "dimension": self.dimension,
            "code": self.code,
            "message": self.message,
            "affected": self.affected,
            "recommendation": self.recommendation
        }


@dataclass
class DimensionScore:
    """Structured score for a single dimension."""
    name: str                       # MODEL | DAX | REPORT | GOVERNANCE
    score: int                      # 0-100
    weight: float                   # From rules.yaml (e.g., 0.35 for model)
    weighted: float                 # score * weight
    issues: List[Issue]             # All issues in this dimension
    bonuses_applied: List[str]      # Names of bonuses that fired
    penalties_applied: List[str]    # Names of penalties that fired
    breakdown: Dict[str, int]       # Detailed breakdown: penalty_name -> -value

    @property
    def critical_issues(self) -> List[Issue]:
        """Filter only CRITICAL issues."""
        return [i for i in self.issues if i.severity == "CRITICAL"]

    @property
    def warnings(self) -> List[Issue]:
        """Filter only WARNING issues."""
        return [i for i in self.issues if i.severity == "WARNING"]

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        return {
            "name": self.name,
            "score": self.score,
            "weight": self.weight,
            "weighted": self.weighted,
            "issues": [issue.to_dict() for issue in self.issues],
            "bonuses_applied": self.bonuses_applied,
            "penalties_applied": self.penalties_applied,
            "breakdown": self.breakdown,
            "critical_issues_count": len(self.critical_issues),
            "warnings_count": len(self.warnings)
        }
