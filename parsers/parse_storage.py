#!/usr/bin/env python3
"""
Storage mode analysis per partition and table.

Reports for every table:
- Partition kind (M, calculated, entity, policy range) and storage mode
  (Import, DirectQuery, Dual, Direct Lake), taking the model default mode into account.
- Aggregation tables (columns with ``alternateOf``).
- Incremental refresh (``refreshPolicy``) and the use of the RangeStart / RangeEnd parameters.

At model level it reports whether the model is composite (more than one storage
mode, or DirectQuery to another semantic model) and structural findings.

Outputs:
- storage.json
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

MODE_LABELS = {
    "import": "Import",
    "directquery": "DirectQuery",
    "dual": "Dual",
    "directlake": "Direct Lake",
    "push": "Push",
    "calculated": "Calculated (DAX, stored as Import)",
    "default": "Model default",
}

FINDINGS = {
    "SM001": {"name": "Composite model", "severity": "INFO",
              "fix": "Review that each table uses the intended storage mode and that cross-mode relationships are needed."},
    "SM002": {"name": "Relationship between Import and DirectQuery tables", "severity": "WARNING",
              "fix": "Set the Import side (usually the dimension) to Dual so the relationship is not limited."},
    "SM003": {"name": "Aggregation table is visible", "severity": "WARNING",
              "fix": "Hide aggregation tables; queries are redirected to them automatically."},
    "SM004": {"name": "Aggregation detail table is not DirectQuery", "severity": "WARNING",
              "fix": "User-defined aggregations (alternateOf) require the detail table in DirectQuery mode."},
    "SM005": {"name": "RangeStart / RangeEnd defined without incremental refresh", "severity": "INFO",
              "fix": "Configure an incremental refresh policy or delete the unused parameters."},
    "SM006": {"name": "Refresh policy does not filter by RangeStart and RangeEnd", "severity": "WARNING",
              "fix": "Filter the policy source query with RangeStart (>=) and RangeEnd (<)."},
    "SM007": {"name": "Incremental refresh on a source that does not fold", "severity": "WARNING",
              "fix": "Use a source that supports query folding; otherwise every partition reads the full source."},
    "SM008": {"name": "RangeStart / RangeEnd are not DateTime parameters", "severity": "WARNING",
              "fix": "Incremental refresh requires both parameters with type DateTime."},
    "SM009": {"name": "Calculated columns on a Direct Lake table", "severity": "WARNING",
              "fix": "Direct Lake tables do not support calculated columns; compute them in the Lakehouse/Warehouse."},
}

DATA_MODES = {"import", "directquery", "dual", "directlake"}


def _norm(mode: Optional[str]) -> Optional[str]:
    return (mode or "").replace(" ", "").lower() or None


class StorageAnalyzer:
    def __init__(self, tables: List[dict], relationships: List[dict], model_structure: Dict[str, Any],
                 power_query: Dict[str, Any]):
        self.tables = [t for t in tables or [] if not t.get("is_auto_date")]
        self.relationships = relationships or []
        self.default_mode = _norm(((model_structure or {}).get("model") or {}).get("default_mode"))
        self.power_query = power_query or {}
        self.queries_by_table = defaultdict(list)
        for q in self.power_query.get("queries", []):
            if q.get("table"):
                self.queries_by_table[q["table"]].append(q)
        self.parameters = {p["name"]: p for p in self.power_query.get("parameters", [])}
        self.findings: List[dict] = []

    def _add(self, code: str, table: str, detail: str) -> None:
        self.findings.append({"code": code, "name": FINDINGS[code]["name"], "severity": FINDINGS[code]["severity"],
                              "table": table, "detail": detail, "fix": FINDINGS[code]["fix"]})

    def _partition_mode(self, p: dict) -> str:
        kind = (p.get("kind") or "").lower()
        mode = _norm(p.get("mode"))
        if kind in ("calculated", "calculationgroup"):
            return "calculated"
        if mode and mode != "default":
            return mode
        return self.default_mode if self.default_mode and self.default_mode != "default" else "import"

    def analyze(self) -> Dict[str, Any]:
        records = [self._table(t) for t in self.tables]
        by_name = {r["table"]: r for r in records}
        self._relationship_findings(by_name)
        self._aggregation_findings(records, by_name)
        self._incremental_findings(records)

        data_modes = {r["storage_mode"] for r in records if r["storage_mode"] in DATA_MODES}
        dq_to_model = [r["table"] for r in records
                       if r["storage_mode"] == "directquery" and "Analysis Services" in r["source_types"]]
        composite = len(data_modes) > 1 or bool(dq_to_model)
        if composite:
            self._add("SM001", "", "Storage modes in use: " + ", ".join(MODE_LABELS.get(m, m) for m in sorted(data_modes))
                      + (f"; DirectQuery to another semantic model: {', '.join(dq_to_model)}" if dq_to_model else ""))

        partitions = [p for r in records for p in r["partitions"]]
        return {
            "analysis_type": "structural",
            "mode_labels": MODE_LABELS,
            "finding_catalog": FINDINGS,
            "default_mode": self.default_mode or "import",
            "tables": records,
            "findings": self.findings,
            "summary": {
                "default_mode": self.default_mode or "import",
                "tables": len(records),
                "partitions": len(partitions),
                "tables_by_mode": dict(Counter(r["storage_mode"] for r in records)),
                "partitions_by_mode": dict(Counter(p["storage_mode"] for p in partitions)),
                "partitions_by_kind": dict(Counter(p["kind"] for p in partitions)),
                "is_composite": composite,
                "directquery_to_semantic_model": dq_to_model,
                "dual_tables": [r["table"] for r in records if r["storage_mode"] == "dual"],
                "direct_lake_tables": [r["table"] for r in records if r["storage_mode"] == "directlake"],
                "aggregation_tables": [r["table"] for r in records if r["aggregation"]],
                "incremental_refresh_tables": [r["table"] for r in records if r["incremental_refresh"]["configured"]],
                "range_parameters_defined": [n for n in ("RangeStart", "RangeEnd") if n in self.parameters],
                "findings_by_code": dict(sorted(Counter(f["code"] for f in self.findings).items())),
            },
        }

    def _table(self, t: dict) -> Dict[str, Any]:
        queries = self.queries_by_table.get(t["name"], [])
        parts = []
        for p in t.get("partitions", []):
            parts.append({
                "name": p.get("name"),
                "kind": (p.get("kind") or "").lower(),
                "declared_mode": p.get("mode"),
                "storage_mode": self._partition_mode(p),
                "source_type": p.get("source_type"),
                "entity_name": p.get("entity_name"),
                "expression_source": p.get("expression_source"),
            })
        modes = {p["storage_mode"] for p in parts}
        storage_mode = next(iter(modes)) if len(modes) == 1 else ("mixed" if modes else "none")

        agg_cols = [{"column": c["name"], **c["alternate_of"]} for c in t.get("columns", []) if c.get("alternate_of")]
        policy = t.get("refresh_policy")
        range_in_m = sorted({n for q in queries for n in q.get("parameters_used", []) if n in ("RangeStart", "RangeEnd")})
        return {
            "table": t["name"],
            "table_kind": t.get("table_kind"),
            "is_hidden": t.get("is_hidden", False),
            "storage_mode": storage_mode,
            "partitions": parts,
            "source_types": sorted({s for q in queries for s in q.get("source_types", [])}),
            "foldable": any(q.get("foldable") for q in queries),
            "calculated_columns": sum(1 for c in t.get("columns", []) if c.get("column_kind") == "CALCULATED"),
            "aggregation": {
                "base_tables": sorted({a["base_table"] for a in agg_cols if a.get("base_table")}
                                      | {(a.get("base_column") or "").split("[")[0].strip("' ") for a in agg_cols
                                         if a.get("base_column") and "[" in a["base_column"]}),
                "columns": agg_cols,
            } if agg_cols else None,
            "incremental_refresh": {
                "configured": policy is not None,
                "policy": policy,
                "filters_by_range": bool(policy and policy.get("source_expression_uses_range")),
                "range_parameters_in_partition_query": range_in_m,
            },
        }

    def _relationship_findings(self, by_name: Dict[str, dict]) -> None:
        for rel in self.relationships:
            a, b = by_name.get(rel.get("from_table")), by_name.get(rel.get("to_table"))
            if not a or not b:
                continue
            modes = {a["storage_mode"], b["storage_mode"]}
            if "directquery" in modes and modes & {"import", "calculated"}:
                imp = a if a["storage_mode"] != "directquery" else b
                self._add("SM002", imp["table"],
                          f"'{rel.get('from_table')}'[{rel.get('from_column')}] → '{rel.get('to_table')}'"
                          f"[{rel.get('to_column')}] joins {MODE_LABELS.get(a['storage_mode'])} with "
                          f"{MODE_LABELS.get(b['storage_mode'])}.")

    def _aggregation_findings(self, records: List[dict], by_name: Dict[str, dict]) -> None:
        for r in records:
            if not r["aggregation"]:
                continue
            if not r["is_hidden"]:
                self._add("SM003", r["table"], f"{len(r['aggregation']['columns'])} aggregation column(s).")
            for base in r["aggregation"]["base_tables"]:
                detail = by_name.get(base)
                if detail and detail["storage_mode"] != "directquery":
                    self._add("SM004", r["table"],
                              f"Detail table '{base}' is {MODE_LABELS.get(detail['storage_mode'], detail['storage_mode'])}.")
        for r in records:
            if r["storage_mode"] == "directlake" and r["calculated_columns"]:
                self._add("SM009", r["table"], f"{r['calculated_columns']} calculated column(s).")

    def _incremental_findings(self, records: List[dict]) -> None:
        configured = [r for r in records if r["incremental_refresh"]["configured"]]
        defined = [n for n in ("RangeStart", "RangeEnd") if n in self.parameters]
        if defined and not configured:
            used = sorted({u for n in defined for u in self.parameters[n].get("used_by", [])})
            self._add("SM005", "", f"Parameters {', '.join(defined)} exist; "
                      + (f"used by {', '.join(used)} but " if used else "not used by any query and ")
                      + "no table has a refresh policy.")
        for n in defined:
            if (self.parameters[n].get("type") or "").lower() != "datetime":
                self._add("SM008", "", f"{n} has type {self.parameters[n].get('type')}.")
        for r in configured:
            if not r["incremental_refresh"]["filters_by_range"]:
                self._add("SM006", r["table"], "The policy source expression does not reference both parameters.")
            if r["source_types"] and not r["foldable"]:
                self._add("SM007", r["table"], f"Source: {', '.join(r['source_types'])}.")


def parse_storage(tables: List[dict], relationships: List[dict], model_structure: Dict[str, Any],
                  power_query: Dict[str, Any], output_file: Optional[str] = None) -> Dict[str, Any]:
    result = StorageAnalyzer(tables, relationships, model_structure, power_query).analyze()
    if output_file:
        out = Path(output_file)
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
    return result
