#!/usr/bin/env python3
"""
Structural analysis of the semantic model (model-level objects and column checks).

Reads model.tmdl, roles/, perspectives/ and cultures/ and combines them with
the parsed tables and relationships to describe:
- model settings (culture, auto date/time, implicit measures, query groups)
- security roles (RLS row filters, OLS column permissions)
- perspectives and cultures/translations
- hierarchies, calculation groups and field parameters
- auto date/time footprint
- structural property coverage (descriptions, formats, folders, sort-by...)
- structural findings on columns and tables (no data profiling involved)

Outputs:
- model_structure.json
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from parsers.dax_lexer import simple_column_refs
from parsers.tmdl_reader import TmdlNode, read_tmdl_file, unquote_name

_NUMERIC_TYPES = {"int64", "double", "decimal"}
_TIME_TOKENS = re.compile(r"(?<![a-z])(h{1,2}|H{1,2}|nn|ss|AM/PM|tt)(?![a-z])")
_INTEGER_FORMAT = re.compile(r"^[#,0\s]*0[#,0\s]*(;[^.]*)?$")
_CURRENCY = re.compile(r"[$€£¥₹]|\\\$|currency", re.IGNORECASE)
_HIGH_CARDINALITY_NAME = re.compile(
    r"(^|[\s_\-])(id|guid|uuid|key|code|number|nr|no|description|descripcion|comment|comments|"
    r"note|notes|email|url|path|address|timestamp)([\s_\-]|$)",
    re.IGNORECASE,
)

SEVERITY_ORDER = {"WARNING": 0, "INFO": 1}


class ModelStructureParser:
    def __init__(
        self,
        tmdl_dir: str,
        tables: List[Dict[str, Any]],
        relationships: Optional[List[Dict[str, Any]]] = None,
        column_usage: Optional[Dict[str, Any]] = None,
    ):
        self.tmdl_dir = Path(tmdl_dir)
        self.tables = tables or []
        self.relationships = relationships or []
        self.column_usage = column_usage or {}
        self.tables_by_name = {t["name"]: t for t in self.tables}
        self.table_alias = {}
        for t in self.tables:
            for alias in (t["name"], t.get("declared_name") or ""):
                if alias:
                    self.table_alias[alias.lower()] = t["name"]
        self.findings: List[Dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------

    def parse(self) -> Dict[str, Any]:
        model_doc = self._read("model.tmdl")
        model_node = model_doc.first("model") if model_doc else None

        model = self._model_settings(model_doc, model_node)
        roles = [self._role(n) for n in self._objects("roles", "role", model_node)]
        perspectives = [self._perspective(n) for n in self._objects("perspectives", "perspective", model_node)]
        cultures = [self._culture(n) for n in self._objects("cultures", "cultureInfo", model_node)]
        hierarchies = self._hierarchies()
        calculation_groups = self._calculation_groups()
        field_parameters = self._field_parameters()
        auto_date = self._auto_date(model)
        coverage = self._property_coverage()

        self._check_model(model, auto_date, roles)
        self._check_columns(roles)
        self._check_objects(calculation_groups, field_parameters)
        self.findings.sort(key=lambda f: (SEVERITY_ORDER.get(f["severity"], 9), f["rule_id"], f["table"], f["object"]))

        return {
            "model": model,
            "roles": roles,
            "perspectives": perspectives,
            "cultures": cultures,
            "hierarchies": hierarchies,
            "calculation_groups": calculation_groups,
            "field_parameters": field_parameters,
            "auto_date_time": auto_date,
            "property_coverage": coverage,
            "structural_findings": self.findings,
            "summary": {
                "tables": len(self.tables),
                "columns": sum(t.get("column_count", 0) for t in self.tables),
                "roles": len(roles),
                "roles_with_row_filters": sum(1 for r in roles if r["has_row_level_security"]),
                "roles_with_object_security": sum(1 for r in roles if r["has_object_level_security"]),
                "perspectives": len(perspectives),
                "cultures": len(cultures),
                "user_hierarchies": len(hierarchies["user_defined"]),
                "calculation_groups": len(calculation_groups),
                "field_parameters": len(field_parameters),
                "auto_date_tables": auto_date["local_date_table_count"] + auto_date["template_table_count"],
                "findings_by_severity": dict(Counter(f["severity"] for f in self.findings)),
                "findings_by_rule": dict(Counter(f["rule_id"] for f in self.findings)),
            },
        }

    # ------------------------------------------------------------------
    # Reading helpers
    # ------------------------------------------------------------------

    def _read(self, relative: str) -> Optional[TmdlNode]:
        path = self.tmdl_dir / relative
        return read_tmdl_file(path) if path.exists() else None

    def _objects(self, folder: str, kind: str, model_node: Optional[TmdlNode]) -> List[TmdlNode]:
        """Objects defined in their own folder plus any declared inline in model.tmdl."""
        nodes: List[TmdlNode] = []
        directory = self.tmdl_dir / folder
        if directory.exists():
            for path in sorted(directory.glob("*.tmdl")):
                nodes.extend(read_tmdl_file(path).find(kind))
        if model_node is not None:
            known = {n.name for n in nodes}
            nodes.extend(n for n in model_node.find(kind) if n.name not in known)
        return nodes

    # ------------------------------------------------------------------
    # Model settings
    # ------------------------------------------------------------------

    @staticmethod
    def _model_settings(document: Optional[TmdlNode], model: Optional[TmdlNode]) -> Dict[str, Any]:
        if model is None:
            return {"found": False, "auto_date_time_enabled": None, "discourage_implicit_measures": False,
                    "query_groups": [], "annotations": []}

        annotations = dict(model.annotations())
        annotations.update(document.annotations())
        query_groups = [g.name for g in model.find("queryGroup") + document.find("queryGroup")]
        access = model.first("dataAccessOptions")
        time_intelligence = annotations.get("__PBI_TimeIntelligenceEnabled")

        return {
            "found": True,
            "name": model.name,
            "culture": model.prop("culture"),
            "source_query_culture": model.prop("sourceQueryCulture"),
            "default_power_bi_data_source_version": model.prop("defaultPowerBIDataSourceVersion"),
            "default_mode": model.prop("defaultMode"),
            "discourage_implicit_measures": model.flag("discourageImplicitMeasures"),
            "auto_date_time_enabled": None if time_intelligence is None else time_intelligence.strip() == "1",
            "data_access_options": sorted(k for k, v in access.properties.items() if v is True) if access else [],
            "query_groups": query_groups,
            "annotations": sorted(annotations),
            "referenced_tables": len([r for r in document.find("ref") if r.name.startswith("table ")]),
        }

    # ------------------------------------------------------------------
    # Security roles
    # ------------------------------------------------------------------

    @staticmethod
    def _role(node: TmdlNode) -> Dict[str, Any]:
        table_permissions = []
        for perm in node.find("tablePermission"):
            filter_expression = perm.expression or perm.prop("filterExpression") or ""
            column_permissions = [
                {"column": c.name, "metadata_permission": c.prop("metadataPermission", "default")}
                for c in perm.find("columnPermission")
            ]
            table_permissions.append({
                "table": perm.name,
                "filter_expression": filter_expression,
                "has_row_filter": bool(filter_expression.strip()),
                "metadata_permission": perm.prop("metadataPermission"),
                "column_permissions": column_permissions,
            })
        members = [
            {"name": m.name, "member_type": m.prop("memberType"), "identity_provider": m.prop("identityProvider")}
            for m in node.find("member")
        ]
        return {
            "name": node.name,
            "description": node.description or None,
            "model_permission": node.prop("modelPermission", "read"),
            "members": members,
            "member_count": len(members),
            "table_permissions": table_permissions,
            "has_row_level_security": any(p["has_row_filter"] for p in table_permissions),
            "has_object_level_security": any(
                p["metadata_permission"] == "none" or any(c["metadata_permission"] == "none" for c in p["column_permissions"])
                for p in table_permissions
            ),
        }

    # ------------------------------------------------------------------
    # Perspectives and cultures
    # ------------------------------------------------------------------

    @staticmethod
    def _perspective(node: TmdlNode) -> Dict[str, Any]:
        tables = []
        for t in node.find("perspectiveTable"):
            tables.append({
                "table": t.name,
                "include_all": t.flag("includeAll"),
                "columns": [c.name for c in t.find("perspectiveColumn")],
                "measures": [m.name for m in t.find("perspectiveMeasure")],
                "hierarchies": [h.name for h in t.find("perspectiveHierarchy")],
            })
        return {"name": node.name, "description": node.description or None, "tables": tables,
                "table_count": len(tables)}

    @staticmethod
    def _culture(node: TmdlNode) -> Dict[str, Any]:
        linguistic = node.properties.get("linguisticMetadata")
        counts = {"captions": 0, "descriptions": 0, "display_folders": 0}
        by_type: Counter = Counter()
        for obj in node.walk():
            translated = False
            for prop, key in (("translatedCaption", "captions"), ("translatedDescription", "descriptions"),
                              ("translatedDisplayFolder", "display_folders")):
                if prop in obj.properties:
                    counts[key] += 1
                    translated = True
            if translated:
                by_type[obj.kind] += 1
        return {
            "name": node.name,
            "has_linguistic_metadata": isinstance(linguistic, str) and bool(linguistic.strip()),
            "translations": counts,
            "translated_objects_by_type": dict(by_type),
            "translated_object_count": sum(by_type.values()),
        }

    # ------------------------------------------------------------------
    # Hierarchies, calculation groups, field parameters
    # ------------------------------------------------------------------

    def _hierarchies(self) -> Dict[str, Any]:
        user_defined, auto_date = [], 0
        for table in self.tables:
            for h in table.get("hierarchies", []) or []:
                if table.get("is_auto_date"):
                    auto_date += 1
                    continue
                user_defined.append({
                    "table": table["name"],
                    "name": h["name"],
                    "levels": [lvl["column"] or lvl["name"] for lvl in h.get("levels", [])],
                    "level_count": len(h.get("levels", [])),
                    "is_hidden": h.get("is_hidden", False),
                    "displayFolder": h.get("displayFolder"),
                    "description": h.get("description"),
                })
        return {"user_defined": user_defined, "auto_date_hierarchy_count": auto_date}

    def _calculation_groups(self) -> List[Dict[str, Any]]:
        groups = []
        for table in self.tables:
            group = table.get("calculation_group")
            if group:
                groups.append({
                    "table": table["name"],
                    "precedence": group["precedence"],
                    "item_count": group["item_count"],
                    "items": [
                        {"name": i["name"], "ordinal": i["ordinal"],
                         "has_format_string_expression": bool(i.get("format_string_expression"))}
                        for i in group["items"]
                    ],
                })
        return groups

    def _field_parameters(self) -> List[Dict[str, Any]]:
        params = []
        for table in self.tables:
            fp = table.get("field_parameter")
            if fp:
                params.append({"table": table["name"], **fp})
        return params

    # ------------------------------------------------------------------
    # Auto date/time
    # ------------------------------------------------------------------

    def _auto_date(self, model: Dict[str, Any]) -> Dict[str, Any]:
        local = [t for t in self.tables if t["name"].startswith("LocalDateTable_")]
        template = [t for t in self.tables if t["name"].startswith("DateTableTemplate_")]
        local_names = {t["name"] for t in local}

        source_columns = []
        for table in self.tables:
            if table.get("is_auto_date"):
                continue
            for col in table.get("columns", []):
                for variation in col.get("variations", []) or []:
                    target = (variation.get("defaultHierarchy") or "").split(".", 1)[0]
                    source_columns.append({
                        "table": table["name"],
                        "column": col["name"],
                        "local_date_table": unquote_name(target) or None,
                    })

        relationships = [r for r in self.relationships if r.get("to_table") in local_names
                         or r.get("from_table") in local_names]
        generated = local + template
        enabled = model.get("auto_date_time_enabled")

        return {
            "enabled": enabled,
            "local_date_table_count": len(local),
            "template_table_count": len(template),
            "generated_columns": sum(t.get("column_count", 0) for t in generated),
            "generated_hierarchies": sum(t.get("hierarchy_count", 0) for t in generated),
            "generated_relationships": len(relationships),
            "source_columns": source_columns,
            "footprint_share_of_tables": round(100 * len(generated) / len(self.tables), 1) if self.tables else 0.0,
            "recommendation": (
                "Disable 'Auto date/time' (File > Options > Current file > Data load) and relate date columns "
                "to a single marked date table. Each LocalDateTable is a hidden calculated table covering the "
                "full date range of its source column."
                if generated or enabled else None
            ),
        }

    # ------------------------------------------------------------------
    # Property coverage
    # ------------------------------------------------------------------

    def _property_coverage(self) -> Dict[str, Any]:
        tables = [t for t in self.tables if not t.get("is_auto_date")]
        columns = [c for t in tables for c in t.get("columns", [])]
        measures = [m for t in tables for m in t.get("measures", [])]
        formattable = [c for c in columns if c.get("dataType") in _NUMERIC_TYPES | {"dateTime"}]

        def pct(part: int, total: int) -> float:
            return round(100 * part / total, 1) if total else 0.0

        def block(items: List[Dict[str, Any]], checks: Dict[str, Any]) -> Dict[str, Any]:
            out: Dict[str, Any] = {"total": len(items)}
            for label, predicate in checks.items():
                count = sum(1 for i in items if predicate(i))
                out[label] = {"count": count, "percentage": pct(count, len(items))}
            return out

        column_block = block(columns, {
            "with_description": lambda c: bool(c.get("description")),
            "with_display_folder": lambda c: bool(c.get("displayFolder")),
            "with_sort_by_column": lambda c: bool(c.get("sortByColumn")),
            "with_data_category": lambda c: bool(c.get("dataCategory")),
            "hidden": lambda c: c.get("is_hidden"),
            "not_available_in_mdx": lambda c: not c.get("is_available_in_mdx", True),
            "data_type_not_declared": lambda c: not c.get("data_type_declared", True),
        })
        column_block["numeric_or_date_with_format_string"] = {
            "count": sum(1 for c in formattable if c.get("formatString")),
            "percentage": pct(sum(1 for c in formattable if c.get("formatString")), len(formattable)),
            "total": len(formattable),
        }
        column_block["summarize_by"] = dict(Counter((c.get("summarizeBy") or "default") for c in columns))
        column_block["by_kind"] = dict(Counter(c.get("column_kind", "DATA") for c in columns))

        return {
            "scope_note": "Auto date/time tables are excluded.",
            "tables": block(tables, {
                "with_description": lambda t: bool(t.get("description")),
                "hidden": lambda t: t.get("is_hidden"),
                "marked_as_date_table": lambda t: t.get("is_marked_date_table"),
            }),
            "columns": column_block,
            "measures": block(measures, {
                "with_description": lambda m: bool(m.get("description")),
                "with_format_string": lambda m: bool(m.get("formatString")) or m.get("has_dynamic_format_string"),
                "with_dynamic_format_string": lambda m: m.get("has_dynamic_format_string"),
                "with_display_folder": lambda m: bool(m.get("displayFolder")),
                "hidden": lambda m: m.get("is_hidden"),
            }),
        }

    # ------------------------------------------------------------------
    # Structural findings
    # ------------------------------------------------------------------

    def _add(self, rule_id: str, severity: str, category: str, object_type: str, table: str, obj: str,
             message: str, recommendation: str) -> None:
        self.findings.append({
            "rule_id": rule_id, "severity": severity, "category": category, "object_type": object_type,
            "table": table, "object": obj, "message": message, "recommendation": recommendation,
        })

    def _check_model(self, model: Dict[str, Any], auto_date: Dict[str, Any], roles: List[Dict[str, Any]]) -> None:
        generated = auto_date["local_date_table_count"] + auto_date["template_table_count"]
        if generated:
            self._add(
                "ST-TBL-01", "WARNING", "Auto date/time", "Model", "", "Auto date/time",
                f"{generated} auto-generated date tables ({auto_date['generated_columns']} columns, "
                f"{auto_date['generated_hierarchies']} hierarchies) for {len(auto_date['source_columns'])} date columns.",
                auto_date["recommendation"],
            )
        if model.get("found") and not model.get("discourage_implicit_measures"):
            self._add(
                "ST-MDL-01", "INFO", "Model settings", "Model", "", "discourageImplicitMeasures",
                "Implicit measures are allowed: numeric columns can be dragged into visuals and aggregated "
                "by their 'Summarize by' setting.",
                "Set discourageImplicitMeasures to true and expose explicit measures.",
            )
        business_tables = [t for t in self.tables if not t.get("is_auto_date")]
        if business_tables and not any(t.get("is_marked_date_table") for t in business_tables):
            self._add(
                "ST-TBL-02", "INFO", "Date table", "Model", "", "Date table",
                "No table is marked as date table (dataCategory: Time).",
                "Mark the calendar table as date table so time-intelligence functions use it.",
            )
        open_roles = [r["name"] for r in roles if not r["table_permissions"]]
        if open_roles:
            self._add(
                "ST-SEC-01", "INFO", "Security", "Role", "", f"{len(open_roles)} roles",
                f"{len(open_roles)} of {len(roles)} roles have no table permissions, so their members can read "
                f"every row and column: {', '.join(open_roles[:8])}" + (" …" if len(open_roles) > 8 else ""),
                "Add row filters (tablePermission) or remove roles that are not needed.",
            )

    def _structural_references(self, roles: List[Dict[str, Any]]) -> Set[Tuple[str, str]]:
        """(table, column) pairs referenced by structure or DAX inside the model."""
        refs: Set[Tuple[str, str]] = set()
        for rel in self.relationships:
            refs.add((rel.get("from_table", ""), rel.get("from_column", "")))
            refs.add((rel.get("to_table", ""), rel.get("to_column", "")))

        for table in self.tables:
            name = table["name"]
            for col in table.get("columns", []):
                if col.get("sortByColumn"):
                    refs.add((name, unquote_name(col["sortByColumn"])))
                for group_by in col.get("group_by_columns", []) or []:
                    refs.add((name, unquote_name(group_by)))
                if col.get("expression"):
                    refs.update(self._dax_column_refs(col["expression"], name))
            for h in table.get("hierarchies", []) or []:
                refs.update((name, lvl["column"]) for lvl in h.get("levels", []) if lvl.get("column"))
            for part in table.get("partitions", []):
                if part.get("kind") == "calculated":
                    refs.update(self._dax_column_refs(part.get("expression", ""), None))
            fp = table.get("field_parameter")
            if fp:
                refs.update((f["table"], f["object"]) for f in fp["fields"])
            group = table.get("calculation_group")
            if group:
                for item in group["items"]:
                    refs.update(self._dax_column_refs(item.get("expression", ""), None))

        for role in roles:
            for perm in role["table_permissions"]:
                refs.update(self._dax_column_refs(perm["filter_expression"], perm["table"]))

        for usage in self.column_usage.get("table_usage", []) or []:
            refs.update((usage["table_name"], c) for c in usage.get("used_column_names", []))
        return refs

    def _dax_column_refs(self, expression: str, default_table: Optional[str]) -> Iterable[Tuple[str, str]]:
        for table, column in simple_column_refs(expression or "", default_table or ""):
            yield (self.table_alias.get(table.lower(), table), column)

    def _check_columns(self, roles: List[Dict[str, Any]]) -> None:
        referenced = self._structural_references(roles)
        auto_date_tables = {t["name"] for t in self.tables if t.get("is_auto_date")}
        relationship_columns = {
            (r.get(f"{side}_table", ""), r.get(f"{side}_column", ""))
            for r in self.relationships for side in ("from", "to")
            if not ({r.get("from_table"), r.get("to_table")} & auto_date_tables)
        }
        names_by_table: Dict[str, Set[str]] = defaultdict(set)

        for table in self.tables:
            if table.get("is_auto_date"):
                continue
            tname = table["name"]
            column_names = {c["name"] for c in table.get("columns", [])}
            structural_refs = self._sort_and_hierarchy_refs(table)
            mdx_candidates = 0

            for col in table.get("columns", []):
                cname, dtype = col["name"], col.get("dataType", "")
                fmt = col.get("formatString") or ""
                in_relationship = (tname, cname) in relationship_columns
                is_referenced = (tname, cname) in referenced

                if in_relationship and dtype == "string":
                    self._add(
                        "ST-COL-01", "WARNING", "Data types", "Column", tname, cname,
                        "Relationship key uses Text data type.",
                        "Use an integer surrogate key: text keys are larger and slower to join.",
                    )

                if dtype == "dateTime" and (fmt == "General Date" or _TIME_TOKENS.search(fmt)):
                    self._add(
                        "ST-COL-02", "WARNING" if in_relationship else "INFO", "Data types", "Column", tname, cname,
                        f"Date/time column keeps a time component (format '{fmt}')"
                        + (" and is used as relationship key." if in_relationship else "."),
                        "If analysis is by day, change the type to Date in Power Query to lower cardinality.",
                    )

                if dtype == "double" and fmt and _INTEGER_FORMAT.match(fmt):
                    self._add(
                        "ST-COL-03", "INFO", "Data types", "Column", tname, cname,
                        f"Decimal number column displayed without decimals (format '{fmt}').",
                        "Use Whole number (int64) if the values are integers.",
                    )

                if dtype == "double" and fmt and _CURRENCY.search(fmt):
                    self._add(
                        "ST-COL-04", "INFO", "Data types", "Column", tname, cname,
                        "Decimal number column with currency format.",
                        "Use Fixed decimal number (decimal) for monetary amounts to avoid floating-point rounding.",
                    )

                summarize = (col.get("summarizeBy") or "").lower()
                if (col.get("is_key") or in_relationship) and dtype in _NUMERIC_TYPES and summarize not in ("", "none"):
                    self._add(
                        "ST-COL-05", "INFO", "Column properties", "Column", tname, cname,
                        f"Key column is aggregated by default (summarizeBy: {summarize}).",
                        "Set 'Summarize by' to None.",
                    )

                if sort_by := col.get("sortByColumn"):
                    if unquote_name(sort_by) not in column_names:
                        self._add(
                            "ST-COL-09", "WARNING", "Integrity", "Column", tname, cname,
                            f"Sort-by column '{sort_by}' does not exist in the table.",
                            "Fix or remove the sortByColumn property.",
                        )

                if (col.get("column_kind") == "DATA" and not is_referenced and not col.get("is_key")
                        and (dtype in ("dateTime", "double") or (dtype == "string" and _HIGH_CARDINALITY_NAME.search(cname)))):
                    self._add(
                        "ST-COL-07", "WARNING", "Unreferenced columns", "Column", tname, cname,
                        f"Unreferenced {dtype} column whose type/name typically has many distinct values.",
                        "Remove it from the model if no report or consumer needs it (structural signal; "
                        "cardinality is not profiled).",
                    )

                if (col.get("is_hidden") and col.get("is_available_in_mdx", True)
                        and not in_relationship and (tname, cname) not in structural_refs):
                    mdx_candidates += 1

                if (not col.get("is_hidden") and col.get("column_kind") == "DATA"
                        and table.get("table_kind") == "MODEL_TABLE"):
                    names_by_table[cname.lower()].add(tname)

            if mdx_candidates:
                self._add(
                    "ST-COL-08", "INFO", "Column properties", "Table", tname, f"{mdx_candidates} columns",
                    f"{mdx_candidates} hidden columns still build attribute hierarchies (isAvailableInMdx: true).",
                    "Set isAvailableInMdx to false on hidden columns not used for sorting, hierarchies or grouping.",
                )

            for h in table.get("hierarchies", []) or []:
                missing = [lvl["column"] for lvl in h.get("levels", []) if lvl.get("column") and lvl["column"] not in column_names]
                if missing:
                    self._add(
                        "ST-HIE-01", "WARNING", "Integrity", "Hierarchy", tname, h["name"],
                        f"Hierarchy levels reference missing columns: {', '.join(missing)}.",
                        "Fix the level column references.",
                    )

        columns_by_table_set: Dict[Tuple[str, ...], List[str]] = defaultdict(list)
        for lowered, table_names in sorted(names_by_table.items()):
            if len(table_names) < 2:
                continue
            display = next(c["name"] for t in table_names for c in self.tables_by_name[t]["columns"]
                           if c["name"].lower() == lowered)
            if any((t, display) in relationship_columns for t in table_names):
                continue
            columns_by_table_set[tuple(sorted(table_names))].append(display)

        for table_names, columns in sorted(columns_by_table_set.items()):
            self._add(
                "ST-COL-06", "INFO", "Duplicated attributes", "Column", ", ".join(table_names),
                ", ".join(columns),
                f"{len(columns)} visible column name(s) repeated in {len(table_names)} tables "
                "that are not related through them.",
                "Keep shared attributes in one dimension table and relate the others, "
                "or rename them if the meaning differs.",
            )

    @staticmethod
    def _sort_and_hierarchy_refs(table: Dict[str, Any]) -> Set[Tuple[str, str]]:
        name = table["name"]
        refs = {(name, unquote_name(c["sortByColumn"])) for c in table.get("columns", []) if c.get("sortByColumn")}
        refs |= {(name, unquote_name(g)) for c in table.get("columns", []) for g in c.get("group_by_columns", []) or []}
        refs |= {(name, lvl["column"]) for h in table.get("hierarchies", []) or [] for lvl in h.get("levels", [])}
        return refs

    def _check_objects(self, calculation_groups: List[Dict[str, Any]], field_parameters: List[Dict[str, Any]]) -> None:
        for group in calculation_groups:
            if not group["item_count"]:
                self._add(
                    "ST-CG-01", "WARNING", "Calculation groups", "Table", group["table"], group["table"],
                    "Calculation group has no calculation items.",
                    "Add calculation items or remove the calculation group.",
                )

        objects = {
            (t["name"], o["name"]) for t in self.tables for o in t.get("columns", []) + t.get("measures", [])
        }
        measure_names = {m["name"] for t in self.tables for m in t.get("measures", [])}
        for fp in field_parameters:
            missing = sorted({
                f"{f['table']}[{f['object']}]" if f["table"] else f"[{f['object']}]"
                for f in fp["fields"]
                if not ((f["table"], f["object"]) in objects or (not f["table"] and f["object"] in measure_names))
            })
            if missing:
                self._add(
                    "ST-FP-01", "WARNING", "Integrity", "Table", fp["table"], fp["table"],
                    f"Field parameter references objects not found in the model: {', '.join(missing[:5])}"
                    + (" …" if len(missing) > 5 else ""),
                    "Update the field parameter definition.",
                )


def parse_model_structure(
    tmdl_dir: str,
    tables: List[Dict[str, Any]],
    relationships: Optional[List[Dict[str, Any]]] = None,
    column_usage: Optional[Dict[str, Any]] = None,
    output_file: Optional[str] = None,
) -> Dict[str, Any]:
    result = ModelStructureParser(tmdl_dir, tables, relationships, column_usage).parse()
    if output_file:
        path = Path(output_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result
