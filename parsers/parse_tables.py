#!/usr/bin/env python3
"""
Parser for Power BI tables from TMDL definition.

Extracts the structure of every table: columns (with all structural
properties), measures inventory, partitions, hierarchies, calculation groups,
field parameters, incremental refresh policies and descriptions.

Outputs:
- tables.json (list of tables; original keys preserved)

Column usage is handled separately by parse_column_usage.py.
"""

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

from parsers.tmdl_reader import TmdlNode, read_tmdl_file, unquote_name

AUTO_DATE_PREFIXES = ("LocalDateTable_", "DateTableTemplate_")

_CALCULATED_TABLE_SIGNALS = (
    "DATATABLE", "SUMMARIZE", "SUMMARIZECOLUMNS", "ADDCOLUMNS", "SELECTCOLUMNS",
    "GENERATESERIES", "CALENDAR", "CALENDARAUTO", "UNION", "FILTER(",
)

# ("Label", NAMEOF('Table'[Object]), ordinal
_FIELD_PARAMETER_ROW = re.compile(
    r"\(\s*\"(?P<label>(?:[^\"]|\"\")*)\"\s*,\s*NAMEOF\(\s*(?P<table>'(?:[^']|'')*'|[\w.]+)?\s*"
    r"\[(?P<object>[^\]]+)\]\s*\)\s*,\s*(?P<ordinal>-?\d+)",
    re.IGNORECASE,
)


def is_auto_date_table(name: str) -> bool:
    return name.startswith(AUTO_DATE_PREFIXES)


class TableParser:
    def __init__(self, tmdl_dir: str):
        self.tmdl_dir = Path(tmdl_dir)
        self.tables: List[Dict[str, Any]] = []

    def parse(self, relationships: List[Dict[str, Any]] = None, measures: List[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        tables_dir = self.tmdl_dir / "tables"
        if not tables_dir.exists():
            return []

        for tmdl_file in sorted(tables_dir.glob("*.tmdl")):
            table_data = self._parse_table_file(tmdl_file, tmdl_file.stem)
            if table_data:
                self.tables.append(table_data)
        return self.tables

    # -------------------------------------------------------------------------
    # Table
    # -------------------------------------------------------------------------

    def _parse_table_file(self, file_path: Path, table_name: str) -> Optional[Dict[str, Any]]:
        document = read_tmdl_file(file_path)
        node = document.first("table")
        if node is None:
            return None

        partitions = [self._parse_partition(p) for p in node.find("partition")]
        calculated_source = any(p["kind"] == "calculated" for p in partitions)
        columns = [self._parse_column(c, calculated_source) for c in node.find("column")]
        measures = [self._parse_measure(m) for m in node.find("measure")]
        hierarchies = [self._parse_hierarchy(h) for h in node.find("hierarchy")]
        calculation_group = self._parse_calculation_group(node)
        field_parameter = self._parse_field_parameter(node, partitions)
        refresh_policy = self._parse_refresh_policy(node)

        dax_sources = " ".join(p["expression"] for p in partitions if p["kind"] == "calculated").upper()
        has_datatable = "DATATABLE" in dax_sources
        has_calculated_table_expression = calculated_source and any(s in dax_sources for s in _CALCULATED_TABLE_SIGNALS)

        hidden_columns = sum(1 for c in columns if c["is_hidden"])
        calculated_columns = sum(1 for c in columns if c["is_calculated"])
        key_like_columns = sum(1 for c in columns if c["is_key"])
        is_auto_date = is_auto_date_table(table_name) or node.flag("showAsVariationsOnly")

        table_kind = self._infer_table_kind(
            table_name=table_name,
            columns=columns,
            measures=measures,
            partitions=partitions,
            has_datatable=has_datatable,
            calculated_source=calculated_source,
            is_auto_date=is_auto_date,
            calculation_group=calculation_group,
            field_parameter=field_parameter,
        )
        data_category = node.prop("dataCategory")

        return {
            "name": table_name,
            "columns": columns,
            "measures": measures,
            "partitions": partitions,

            # Backward-compatible fields
            "column_count": len(columns),
            "measure_count": len(measures),
            "is_calculation": table_kind in ("CALCULATION", "CALCULATION_GROUP"),
            "is_parameter": table_kind in ("PARAMETER", "FIELD_PARAMETER"),
            "has_measures": bool(measures),
            "has_calculated_columns": calculated_columns > 0,
            "file": str(file_path),

            # Structural metadata
            "declared_name": node.name,
            "table_kind": table_kind,
            "description": self._description(node),
            "lineageTag": node.prop("lineageTag"),
            "sourceLineageTag": node.prop("sourceLineageTag"),
            "dataCategory": data_category,
            "is_marked_date_table": (data_category or "").lower() == "time",
            "is_hidden": node.flag("isHidden"),
            "is_private": node.flag("isPrivate"),
            "is_auto_date": is_auto_date,
            "has_datatable": has_datatable,
            "has_calculated_table_expression": has_calculated_table_expression,
            "partition_count": len(partitions),
            "hidden_column_count": hidden_columns,
            "calculated_column_count": calculated_columns,
            "key_like_column_count": key_like_columns,
            "hierarchy_count": len(hierarchies),
            "data_type_distribution": dict(Counter(c["dataType"] for c in columns)),
            "composition": {
                "columns": len(columns),
                "measures": len(measures),
                "calculated_columns": calculated_columns,
                "hidden_columns": hidden_columns,
                "key_like_columns": key_like_columns,
                "hierarchies": len(hierarchies),
            },
            "hierarchies": hierarchies,
            "calculation_group": calculation_group,
            "field_parameter": field_parameter,
            "refresh_policy": refresh_policy,
            "annotations": self._annotations(node),
            "source": {
                "file": self._relative_path(file_path),
                "line": node.line,
            },
        }

    # -------------------------------------------------------------------------
    # Columns
    # -------------------------------------------------------------------------

    def _parse_column(self, node: TmdlNode, calculated_source: bool) -> Dict[str, Any]:
        declared_type = node.prop("dataType")
        data_type = declared_type or "unknown"
        source_column = node.prop("sourceColumn")
        data_category = node.prop("dataCategory")
        expression = node.expression.strip()
        is_calculated = bool(expression)
        is_key = self._infer_key_column(node.name, source_column)

        if is_calculated:
            column_kind = "CALCULATED"
        elif calculated_source:
            column_kind = "CALCULATED_TABLE_COLUMN"
        else:
            column_kind = "DATA"

        parameter_metadata = next(
            (p.expression for p in node.find("extendedProperty") if p.name == "ParameterMetadata"), None
        )
        related = node.first("relatedColumnDetails")
        alternate = node.first("alternateOf")

        return {
            "name": node.name,
            "dataType": data_type,

            # Backward-compatible field
            "is_calculated": is_calculated,

            "column_kind": column_kind,
            "data_type_declared": declared_type is not None,
            "expression": expression,
            "sourceColumn": source_column,
            "formatString": node.prop("formatString"),
            "summarizeBy": node.prop("summarizeBy"),
            "dataCategory": data_category,
            "displayFolder": node.prop("displayFolder"),
            "sortByColumn": node.prop("sortByColumn"),
            "description": self._description(node),
            "lineageTag": node.prop("lineageTag"),
            "sourceLineageTag": node.prop("sourceLineageTag"),
            "is_hidden": node.flag("isHidden"),
            "is_available_in_mdx": not (node.prop("isAvailableInMdx", "true").lower() == "false"),
            "is_key": is_key,
            "is_model_key": node.flag("isKey"),
            "is_name_inferred": node.flag("isNameInferred"),
            "is_field_parameter_fields": bool(parameter_metadata and re.search(r'"kind"\s*:\s*2', parameter_metadata)),
            "has_parameter_metadata": parameter_metadata is not None,
            "group_by_columns": [related.prop("groupByColumn")] if related and related.prop("groupByColumn") else [],
            "alternate_of": {
                "base_column": alternate.prop("baseColumn"),
                "base_table": alternate.prop("baseTable"),
                "summarization": alternate.prop("summarization"),
            } if alternate else None,
            "variations": [
                {
                    "name": v.name,
                    "is_default": v.flag("isDefault"),
                    "relationship": v.prop("relationship"),
                    "defaultHierarchy": v.prop("defaultHierarchy"),
                }
                for v in node.find("variation")
            ],
            "semantic_role": self._infer_column_semantic_role(node.name, data_type, is_key, data_category),
            "annotations": self._annotations(node),
            "source": {"line": node.line},
        }

    # -------------------------------------------------------------------------
    # Measures (inventory only; DAX analysis lives in parse_measures.py)
    # -------------------------------------------------------------------------

    def _parse_measure(self, node: TmdlNode) -> Dict[str, Any]:
        return {
            "name": node.name,
            "expression_preview": self._expression_preview(node.expression),
            "formatString": node.prop("formatString"),
            "has_dynamic_format_string": "formatStringDefinition" in node.properties,
            "displayFolder": node.prop("displayFolder"),
            "dataCategory": node.prop("dataCategory"),
            "description": self._description(node),
            "is_hidden": node.flag("isHidden"),
            "lineageTag": node.prop("lineageTag"),
            "source": {"line": node.line},
        }

    # -------------------------------------------------------------------------
    # Partitions
    # -------------------------------------------------------------------------

    def _parse_partition(self, node: TmdlNode) -> Dict[str, Any]:
        kind = (node.expression or "m").strip().lower()
        source = node.prop("source", "") or ""
        entity = node.first("source")
        return {
            "name": node.name,
            "kind": kind,
            "mode": node.prop("mode"),
            "query_group": node.prop("queryGroup"),
            "source_type": self._infer_partition_source_type(kind, source),
            "has_m_expression": kind == "m" and bool(source),
            "has_datatable": "DATATABLE" in source.upper(),
            "expression": source,
            "source_preview": self._expression_preview(source),
            "entity_name": entity.prop("entityName") if entity else None,
            "schema_name": entity.prop("schemaName") if entity else None,
            "expression_source": entity.prop("expressionSource") if entity else None,
            "source": {"line": node.line},
        }

    @staticmethod
    def _infer_partition_source_type(kind: str, source: str) -> str:
        upper = source.upper()
        lower = source.lower()

        if kind == "calculated":
            return "DATATABLE" if "DATATABLE" in upper else "DAX"
        if kind == "entity":
            return "Entity (Direct Lake / DirectQuery to model)"
        if "DATABRICKS" in upper:
            return "Databricks"
        if "SQL.DATABASE" in upper or "SQL.DATABASES" in upper:
            return "SQL"
        if "EXCEL.WORKBOOK" in upper or ".xlsx" in lower or ".xls" in lower:
            return "Excel"
        if "CSV.DOCUMENT" in upper or ".csv" in lower:
            return "CSV/Text"
        if "SHAREPOINT" in upper:
            return "SharePoint"
        if "WEB.CONTENTS" in upper or "https://" in lower or "http://" in lower:
            return "Web"
        if source:
            return "Power Query"
        return "Unknown"

    # -------------------------------------------------------------------------
    # Hierarchies, calculation groups, field parameters, refresh policy
    # -------------------------------------------------------------------------

    def _parse_hierarchy(self, node: TmdlNode) -> Dict[str, Any]:
        levels = []
        for index, level in enumerate(node.find("level")):
            ordinal = level.prop("ordinal")
            levels.append({
                "name": level.name,
                "column": unquote_name(level.prop("column", "") or ""),
                "ordinal": int(ordinal) if ordinal and ordinal.lstrip("-").isdigit() else index,
            })
        return {
            "name": node.name,
            "description": self._description(node),
            "displayFolder": node.prop("displayFolder"),
            "is_hidden": node.flag("isHidden"),
            "lineageTag": node.prop("lineageTag"),
            "levels": sorted(levels, key=lambda lvl: lvl["ordinal"]),
            "source": {"line": node.line},
        }

    def _parse_calculation_group(self, table: TmdlNode) -> Optional[Dict[str, Any]]:
        group = table.first("calculationGroup")
        if group is None:
            return None
        items = []
        for index, item in enumerate(group.find("calculationItem")):
            ordinal = item.prop("ordinal")
            items.append({
                "name": item.name,
                "ordinal": int(ordinal) if ordinal and ordinal.lstrip("-").isdigit() else index,
                "expression": item.expression,
                "format_string_expression": item.properties.get("formatStringDefinition") or None,
                "description": self._description(item),
                "source": {"line": item.line},
            })
        precedence = group.prop("precedence")
        return {
            "precedence": int(precedence) if precedence and precedence.lstrip("-").isdigit() else 0,
            "items": sorted(items, key=lambda i: i["ordinal"]),
            "item_count": len(items),
            "has_multiple_or_empty_selection": bool(
                group.first("multipleOrEmptySelectionExpression") or group.first("noSelectionExpression")
                or "multipleOrEmptySelectionExpression" in group.properties
                or "noSelectionExpression" in group.properties
            ),
        }

    def _parse_field_parameter(self, table: TmdlNode, partitions: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        columns = table.find("column")
        fields_column = next(
            (c for c in columns for p in c.find("extendedProperty")
             if p.name == "ParameterMetadata" and re.search(r'"kind"\s*:\s*2', p.expression)),
            None,
        )
        if fields_column is None:
            return None

        display_column = next(
            (c for c in columns
             for d in c.find("relatedColumnDetails")
             if unquote_name(d.prop("groupByColumn", "") or "") == fields_column.name),
            None,
        )
        order_column = (display_column.prop("sortByColumn") if display_column else None) or fields_column.prop("sortByColumn")

        source = " ".join(p["expression"] for p in partitions)
        fields = []
        for match in _FIELD_PARAMETER_ROW.finditer(source):
            table_ref = unquote_name(match.group("table") or "")
            fields.append({
                "label": match.group("label").replace('""', '"'),
                "table": table_ref,
                "object": match.group("object"),
                "ordinal": int(match.group("ordinal")),
            })

        return {
            "display_column": display_column.name if display_column else None,
            "fields_column": fields_column.name,
            "order_column": unquote_name(order_column) if order_column else None,
            "fields": fields,
            "field_count": len(fields),
            "distinct_objects": len({(f["table"], f["object"]) for f in fields}),
        }

    @staticmethod
    def _parse_refresh_policy(table: TmdlNode) -> Optional[Dict[str, Any]]:
        policy = table.first("refreshPolicy")
        if policy is None:
            return None
        return {
            key: value for key, value in policy.properties.items()
            if key not in ("sourceExpression", "pollingExpression")
        } | {
            "has_polling_expression": "pollingExpression" in policy.properties,
            "source_expression_uses_range": bool(
                re.search(r"\bRangeStart\b", str(policy.prop("sourceExpression") or ""))
                and re.search(r"\bRangeEnd\b", str(policy.prop("sourceExpression") or ""))
            ),
        }

    # -------------------------------------------------------------------------
    # Helpers
    # -------------------------------------------------------------------------

    @staticmethod
    def _description(node: TmdlNode) -> Optional[str]:
        return node.description or node.prop("description") or None

    @staticmethod
    def _annotations(node: TmdlNode) -> List[Dict[str, str]]:
        return [{"name": a.name, "value": a.expression} for a in node.find("annotation")]

    @staticmethod
    def _expression_preview(expression: str, max_length: int = 300) -> str:
        compact = re.sub(r"\s+", " ", expression or "").strip()
        return compact[:max_length] + "..." if len(compact) > max_length else compact

    @staticmethod
    def _infer_key_column(column_name: str, source_column: Optional[str]) -> bool:
        text = f"{column_name or ''} {source_column or ''}".lower()
        key_patterns = ["_id", " id", "id_", "key", "code", "codigo", "código", "sk_", "bk_"]
        return any(pattern in text for pattern in key_patterns)

    @staticmethod
    def _infer_column_semantic_role(
        column_name: str,
        data_type: str,
        is_key: bool,
        data_category: Optional[str]
    ) -> str:
        name = (column_name or "").lower()
        dtype = (data_type or "").lower()
        category = (data_category or "").lower()

        if is_key:
            return "KEY"
        if dtype in {"datetime", "date"} or "date" in name or "fecha" in name:
            return "DATE"
        if dtype in {"double", "decimal", "int64", "int32", "currency"}:
            return "NUMERIC"
        if category in {"city", "country", "stateorprovince", "postalcode", "latitude", "longitude"}:
            return "GEOGRAPHY"
        if any(word in name for word in ("name", "nombre", "description", "descripcion", "descripción")):
            return "ATTRIBUTE"
        if dtype == "boolean":
            return "FLAG"
        return "ATTRIBUTE"

    @staticmethod
    def _infer_table_kind(
        table_name: str,
        columns: List[Dict[str, Any]],
        measures: List[Dict[str, Any]],
        partitions: List[Dict[str, Any]],
        has_datatable: bool,
        calculated_source: bool,
        is_auto_date: bool,
        calculation_group: Optional[Dict[str, Any]],
        field_parameter: Optional[Dict[str, Any]],
    ) -> str:
        """Structural table kind (independent from the FACT/DIMENSION classification)."""
        name = table_name.lower()

        if is_auto_date:
            return "AUTO_DATE"
        if calculation_group:
            return "CALCULATION_GROUP"
        if field_parameter:
            return "FIELD_PARAMETER"
        if measures and len(columns) <= 1:
            return "CALCULATION"
        if measures and ("measure" in name or "calculation" in name or "kpi" in name):
            return "CALCULATION"
        if any(c.get("has_parameter_metadata") for c in columns):
            return "PARAMETER"
        if has_datatable and len(columns) <= 5:
            return "PARAMETER"
        if "param" in name or "slicer" in name:
            return "PARAMETER"
        if calculated_source:
            return "CALCULATED_TABLE"
        if partitions:
            return "MODEL_TABLE"
        return "UNKNOWN"

    def _relative_path(self, file_path: Path) -> str:
        try:
            return str(file_path.relative_to(self.tmdl_dir))
        except ValueError:
            return str(file_path)


def parse_tables(tmdl_dir: str, output_file: str = None, relationships: List[Dict[str, Any]] = None, measures: List[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Parse all tables; keeps the backward-compatible list output."""
    tables = TableParser(tmdl_dir).parse(relationships=relationships, measures=measures)

    if output_file:
        output_path = Path(output_file)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(tables, f, indent=2, ensure_ascii=False)

    return tables


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: python parse_tables.py <tmdl_dir> [output_file]")
        sys.exit(1)

    result = parse_tables(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "tables.json")
    print(f"✓ Parsed {len(result)} tables")
    print(f"  Columns: {sum(t['column_count'] for t in result)}")
    print(f"  Measures: {sum(t['measure_count'] for t in result)}")
