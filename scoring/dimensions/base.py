"""
Base class for all scoring dimensions.

Provides common interface and utility methods for penalty/bonus application.
"""

from abc import ABC, abstractmethod
from typing import Dict, List, Any, Optional

from ..models import Issue, DimensionScore


class BaseDimension(ABC):
    """
    Base class for all scoring dimensions.
    
    Subclasses implement calculate() to return DimensionScore.
    """

    DIMENSION_NAME: str = ""

    def __init__(self, data: Dict[str, Any], rules: Dict[str, Any], weight: float = 1.0):
        """
        Initialize dimension scorer.
        
        Args:
            data: Parsed JSON data (tables, relationships, measures, pages, etc)
            rules: Rules from rules.yaml for this dimension
            weight: Weight from scoring.weights (e.g., 0.35 for model)
        """
        self.data = data
        self.rules = rules
        self.weight = weight
        
        self.score = 100
        self.issues: List[Any] = []
        self.bonuses_applied: List[str] = []
        self.penalties_applied: List[str] = []
        self.breakdown: Dict[str, int] = {}
    
    @abstractmethod
    def calculate(self) -> DimensionScore:
        """
        Calculate dimension score and return structured result.
        
        Must be implemented by subclasses.
        """
        raise NotImplementedError

    def _make_dimension_score(self) -> DimensionScore:
        """Create DimensionScore object."""
        return DimensionScore(
            name=self.DIMENSION_NAME,
            score=max(0, min(100, self.score)),
            weight=self.weight,
            weighted=round(self.score * self.weight, 2),
            issues=self.issues,
            bonuses_applied=self.bonuses_applied,
            penalties_applied=self.penalties_applied,
            breakdown=self.breakdown
        )
    
    # ========================================================================
    # Utility Methods for Penalty/Bonus Application
    # ========================================================================
    
    def _apply_penalty(
        self,
        key: str,
        value: int,
        label: str,
        affected: Optional[List[str]] = None,
        severity: str = "WARNING"
    ) -> None:
        """
        Apply a penalty and create associated Issue.
        
        Args:
            key: Rule key from rules.yaml (e.g., "no_relationships")
            value: Points to subtract
            label: Human-readable label from rules.yaml
            affected: List of affected table/measure names
            severity: CRITICAL | WARNING | INFO
        """
        if value <= 0:
            return
        
        self.score -= value
        self.penalties_applied.append(key)
        self.breakdown[key] = -value
        
        # Create Issue (code is populated later by the engine for uniqueness)
        issue = Issue(
            severity=severity,
            dimension=self.__class__.__name__.replace("Dimension", "").upper(),
            code="",  # Will be filled by engine
            message=label,
            affected=affected or []
        )
        self.issues.append(issue)
    
    def _apply_bonus(self, key: str, value: int, label: str) -> None:
        """
        Apply a bonus and track it.
        
        Args:
            key: Rule key from rules.yaml
            value: Points to add
            label: Human-readable label
        """
        if value <= 0:
            return
        
        self.score += value
        self.bonuses_applied.append(key)
        self.breakdown[key] = value
    
    def _clamp_score(self, min_val: int = 0, max_val: int = 100) -> None:
        """Clamp score to valid range."""
        self.score = max(min_val, min(max_val, self.score))
    
    def _apply_ceiling(self, ceiling: int) -> None:
        """Apply maximum score ceiling (e.g., for schema type)."""
        self.score = min(self.score, ceiling)
