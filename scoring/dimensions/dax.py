"""
DAX Quality Dimension Scorer.

Consumes:
- measures.json: anti-patterns, VAR usage and format strings detected by the
  DAX lexer/parser (parsers/dax_lexer.py) — no regex over DAX here
- references.json (optional): duplicate measure groups

Evaluates:
- FILTER over full tables, nested iterators, complex measures without VAR
- Format strings
- Duplicate logic
- Measure organization
"""

from typing import Any, Dict, List

from parsers.dax_lexer import LPAREN, RPAREN, tokenize

from .base import BaseDimension, DimensionScore

DEDICATED_MEASURE_TABLES = ["_Measures", "Calculations", "_Calculations"]


def _codes(measure: Dict[str, Any]) -> set:
    return {a.get("code") for a in measure.get("antipattern_analysis", {}).get("antipatterns", [])}


class DAXQualityDimension(BaseDimension):
    """Scores DAX quality from the structural analysis of each measure."""

    def __init__(self, data: Dict[str, Any], rules: Dict[str, Any], weight: float = 0.25):
        super().__init__(data, rules, weight)
        self.measures = data.get("measures", [])
        self.references = data.get("references", {}) or {}

    def _penalize(self, key: str, affected: List[str], severity: str, unit: int = None) -> None:
        if not affected:
            return
        rule = self.rules["penalties"][key]
        per = rule.get("per_measure", rule.get("per_pair", 0))
        self._apply_penalty(key, min(rule["max"], (unit or len(affected)) * per), rule["label"],
                            affected=affected, severity=severity)

    def calculate(self) -> DimensionScore:
        if not self.measures:
            return self._make_dimension_score()

        name = lambda m: m.get("name", "Unknown")
        self._penalize("filter_over_full_table", [name(m) for m in self.measures if "DAX001" in _codes(m)], "WARNING")
        complex_measures = [m for m in self.measures if self._is_complex(m)]
        self._penalize("no_var_in_complex_measure",
                       [name(m) for m in complex_measures if not m.get("variables_count")], "WARNING")
        self._penalize("nested_iterators", [name(m) for m in self.measures if "DAX002" in _codes(m)], "WARNING")
        self._penalize("measure_without_format", [name(m) for m in self.measures if "DAX009" in _codes(m)], "INFO")

        groups = self.references.get("duplicates", {}).get("identical_groups", [])
        if groups and "duplicate_logic" in self.rules.get("penalties", {}):
            pairs = sum(len(g["measures"]) - 1 for g in groups)
            self._penalize("duplicate_logic", [" = ".join(m["name"] for m in g["measures"]) for g in groups],
                           "INFO", unit=pairs)

        outside = [name(m) for m in self.measures if m.get("table") not in DEDICATED_MEASURE_TABLES]
        if outside and len(outside) / len(self.measures) > 0.1:
            rule = self.rules["penalties"]["measures_outside_dedicated_table"]
            self._apply_penalty("measures_outside_dedicated_table",
                                min(rule["max"], len(outside) * rule["per_measure"]), rule["label"],
                                affected=outside[:10], severity="INFO")

        if all(m.get("table") in DEDICATED_MEASURE_TABLES for m in self.measures):
            bonus = self.rules["bonuses"]["all_measures_in_dedicated_table"]
            self._apply_bonus("all_measures_in_dedicated_table", bonus["value"], bonus["label"])

        if complex_measures:
            rate = sum(1 for m in complex_measures if m.get("variables_count")) / len(complex_measures)
            bonus = self.rules["bonuses"]["var_usage_rate"]
            if rate >= bonus["threshold"]:
                self._apply_bonus("var_usage_rate", bonus["value"], bonus["label"])

        self._clamp_score()
        return self._make_dimension_score()

    def _is_complex(self, measure: Dict[str, Any]) -> bool:
        """Complex if the original expression spans several lines or nests calls deeply."""
        thresholds = self.rules["thresholds"]
        raw = measure.get("expression_raw") or measure.get("expression", "")
        lines = len([line for line in raw.splitlines() if line.strip()])
        nesting = self._nesting_depth(raw)
        return lines >= thresholds["complex_measure_min_lines"] or nesting > thresholds["max_measure_nesting_depth"]

    @staticmethod
    def _nesting_depth(expression: str) -> int:
        depth = best = 0
        for tok in tokenize(expression):
            if tok.kind == LPAREN:
                depth += 1
                best = max(best, depth)
            elif tok.kind == RPAREN:
                depth = max(0, depth - 1)
        return best

    def _make_dimension_score(self) -> DimensionScore:
        return DimensionScore(
            name="DAX",
            score=max(0, min(100, self.score)),
            weight=self.weight,
            weighted=round(self.score * self.weight, 2),
            issues=self.issues,
            bonuses_applied=self.bonuses_applied,
            penalties_applied=self.penalties_applied,
            breakdown=self.breakdown,
        )
