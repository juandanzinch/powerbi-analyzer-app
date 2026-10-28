#!/usr/bin/env python3
"""
Parser for Power BI data sources.

Builds a flat list with every source object found in the semantic model
(expressions.tmdl and the M partitions of tables/*.tmdl):

- Databricks connections: host, HTTP path, catalog, schemas and tables.
- Other databases (SQL Server / Fabric, Oracle, ...): server, database, schemas, tables.
- Files (Excel, CSV, JSON, ...) on SharePoint, web or local paths: path and file type.
- Tables created inside Power Query (Enter Data / #table).
- References to other queries of the model.

Parameters and text expressions (e.g. SQL strings) are resolved and used to
complete the sources that reference them.

Outputs:
- datasources.json
"""

import base64
import hashlib
import json
import re
import zlib
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import unquote, urlparse


DATABRICKS_RE = re.compile(r"\b(Databricks(?:MultiCloud)?\.(?:Catalogs|Query|Contents))\s*\(")

DATABASE_CONNECTORS = {
    "Sql.Database": "SQL Server",
    "Sql.Databases": "SQL Server",
    "AnalysisServices.Database": "Analysis Services",
    "Oracle.Database": "Oracle",
    "PostgreSQL.Database": "PostgreSQL",
    "MySQL.Database": "MySQL",
    "Snowflake.Databases": "Snowflake",
    "GoogleBigQuery.Database": "BigQuery",
    "AmazonRedshift.Database": "Amazon Redshift",
    "Odbc.DataSource": "ODBC",
    "Odbc.Query": "ODBC",
    "OData.Feed": "OData",
    "CommonDataService.Database": "Dataverse",
    "PowerPlatform.Dataflows": "Power Platform Dataflow",
    "PowerBI.Dataflows": "Power BI Dataflow",
    "Lakehouse.Contents": "Fabric Lakehouse",
}
DATABASE_RE = re.compile(r"\b(" + "|".join(map(re.escape, DATABASE_CONNECTORS)) + r")\s*\(")

FILE_ACCESS_CONNECTORS = {
    "Web.Contents", "File.Contents",
    "SharePoint.Files", "SharePoint.Contents", "SharePoint.Tables",
    "Folder.Files", "Folder.Contents",
    "AzureStorage.BlobContents", "AzureStorage.Blobs", "AzureStorage.DataLake",
}
FOLDER_CONNECTORS = {
    "SharePoint.Files", "SharePoint.Contents", "Folder.Files", "Folder.Contents",
    "AzureStorage.Blobs", "AzureStorage.DataLake",
}
FILE_ACCESS_RE = re.compile(r"\b(" + "|".join(map(re.escape, FILE_ACCESS_CONNECTORS)) + r")\s*\(")

FILE_FORMAT_FUNCTIONS = {
    "Excel.Workbook": "Excel",
    "Csv.Document": "CSV",
    "Json.Document": "JSON",
    "Xml.Tables": "XML",
    "Xml.Document": "XML",
    "Parquet.Document": "Parquet",
    "Pdf.Tables": "PDF",
    "Lines.FromBinary": "Text",
    "Web.Page": "HTML",
}
EXTENSION_FORMATS = {
    "xlsx": "Excel", "xlsm": "Excel", "xlsb": "Excel", "xls": "Excel",
    "csv": "CSV", "txt": "Text", "json": "JSON", "xml": "XML",
    "parquet": "Parquet", "pdf": "PDF",
}
FILE_NAME_LITERAL_RE = re.compile(
    r'"([^"]+\.(?:' + "|".join(EXTENSION_FORMATS) + r'))"', re.IGNORECASE
)

ENTER_DATA_RE = re.compile(
    r'Table\.FromRows\s*\(\s*Json\.Document\s*\(\s*Binary\.Decompress\s*\(\s*'
    r'Binary\.FromText\s*\(\s*"([^"]*)"'
)
HASH_TABLE_RE = re.compile(r"#table\s*\(")
NATIVE_QUERY_RE = re.compile(r"\bValue\.NativeQuery\s*\(")

NAV_NAME_KIND_RE = re.compile(r'\[\s*Name\s*=\s*"((?:[^"]|"")*)"\s*,\s*Kind\s*=\s*"(\w+)"\s*\]')
NAV_ITEM_RE = re.compile(
    r'\[\s*(?:Schema\s*=\s*"((?:[^"]|"")*)"\s*,\s*)?Item\s*=\s*"((?:[^"]|"")*)"'
    r'(?:\s*,\s*Kind\s*=\s*"(\w+)")?\s*\]'
)

_SQL_IDENT = r'(?:`[^`]+`|\[[^\]]+\]|"[^"]+"|[A-Za-z_][\w$]*)'
SQL_TABLE_RE = re.compile(
    r"\b(?:FROM|JOIN)\s+(" + _SQL_IDENT + r"(?:\s*\.\s*" + _SQL_IDENT + r"){0,2})",
    re.IGNORECASE,
)
SQL_CTE_RE = re.compile(r"(?:\bWITH|,)\s*([A-Za-z_]\w*)\s+AS\s*\(", re.IGNORECASE)

M_TOKEN_RE = re.compile(r'#"(?:[^"]|"")*"|"(?:[^"]|"")*"|[A-Za-z_][\w.]*')
M_ESCAPES = {"lf": "\n", "cr": "\r", "tab": "\t", "cr,lf": "\r\n"}

EXPRESSION_HEADER_RE = re.compile(r"^expression\s+('(?:[^']|'')*'|[^\s=]+)\s*=\s*(.*)$")
TABLE_HEADER_RE = re.compile(r"^table\s+(.+?)\s*$")
PARTITION_HEADER_RE = re.compile(r"^\s+partition\s+('(?:[^']|'')*'|[^\s=]+)\s*=\s*(\w+)")
SOURCE_LINE_RE = re.compile(r"^\s*source\s*=\s*(.*)$")

SKIPPED_PARTITION_KINDS = {"calculated", "calculationgroup"}


# -----------------------------------------------------------------------------
# M / TMDL text helpers
# -----------------------------------------------------------------------------

def _string_end(text: str, i: int) -> int:
    """Index right after the M string literal that opens at text[i]."""
    j, n = i + 1, len(text)
    while j < n:
        if text[j] == '"':
            if j + 1 < n and text[j + 1] == '"':
                j += 2
                continue
            return j + 1
        j += 1
    return n


def _strip_m_comments(text: str) -> str:
    out, i, n = [], 0, len(text)
    while i < n:
        if text[i] == '"':
            j = _string_end(text, i)
            out.append(text[i:j])
            i = j
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j == -1 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j == -1 else j + 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def _split_top_level(text: str, sep: str = ",") -> List[str]:
    parts, depth, start, i, n = [], 0, 0, 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i = _string_end(text, i)
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == sep and depth == 0:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    parts.append(text[start:])
    return [p.strip() for p in parts]


def _group_args(text: str, open_idx: int) -> Tuple[List[str], int]:
    """Split the top-level items of the (), [] or {} group opening at text[open_idx]."""
    depth, i, n = 0, open_idx, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i = _string_end(text, i)
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                inner = text[open_idx + 1:i]
                return (_split_top_level(inner) if inner.strip() else []), i + 1
        i += 1
    return _split_top_level(text[open_idx + 1:]), n


def _is_string_literal(text: str) -> bool:
    text = text.strip()
    return text.startswith('"') and _string_end(text, 0) == len(text)


def _decode_m_string(literal: str) -> str:
    body = literal.strip()[1:-1].replace('""', '"')

    def _escape(match: re.Match) -> str:
        key = match.group(1).lower().replace(" ", "")
        if key in M_ESCAPES:
            return M_ESCAPES[key]
        if re.fullmatch(r"[0-9a-f]{4}|[0-9a-f]{8}", key):
            return chr(int(key, 16))
        return match.group(0)

    return re.sub(r"#\(([^)]*)\)", _escape, body)


def _identifier_name(text: str) -> Optional[str]:
    text = text.strip()
    quoted = re.fullmatch(r'#"((?:[^"]|"")*)"', text)
    if quoted:
        return quoted.group(1).replace('""', '"')
    if re.fullmatch(r"[A-Za-z_][\w.]*", text):
        return text
    return None


def _unquote_tmdl_name(name: str) -> str:
    name = name.strip()
    if len(name) >= 2 and name.startswith("'") and name.endswith("'"):
        return name[1:-1].replace("''", "'")
    return name


def _indent(line: str) -> int:
    tabs = len(line) - len(line.lstrip("\t"))
    if tabs:
        return tabs
    return (len(line) - len(line.lstrip(" "))) // 4


def _unique(items: List[Any]) -> List[Any]:
    seen, out = set(), []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _sql_tables(sql: str) -> List[Tuple[Optional[str], Optional[str], str]]:
    """Return (catalog, schema, table) references found in FROM/JOIN clauses."""
    sql = re.sub(r"--[^\n]*|/\*.*?\*/", " ", sql, flags=re.DOTALL)
    ctes = {name.lower() for name in SQL_CTE_RE.findall(sql)}
    refs = []
    for match in SQL_TABLE_RE.finditer(sql):
        parts = [p.strip().strip('`[]"') for p in re.split(r"\s*\.\s*", match.group(1))]
        if len(parts) == 1 and parts[0].lower() in ctes:
            continue
        parts = [None] * (3 - len(parts)) + parts
        refs.append((parts[0], parts[1], parts[2]))
    return _unique(refs)


class DataSourceParser:
    """Extracts a list of source tables/files from a Power BI TMDL directory."""

    def __init__(self, tmdl_dir: str):
        self.tmdl_dir = Path(tmdl_dir)
        self.issues: List[str] = []
        self.recommendations: List[str] = []
        self._expression_bodies: Dict[str, str] = {}
        self._text_values: Dict[str, str] = {}
        self._known_names: Set[str] = set()
        self.objects: List[Dict[str, Any]] = []
        # Power Query parameters: name -> {"value", "literal", "type"}
        self.parameter_values: Dict[str, Dict[str, Any]] = {}

    def parse(self) -> Dict[str, Any]:
        objects = self._collect_objects()
        self.objects = objects

        if not objects:
            self.issues.append("No M expressions or table partitions were found for data source analysis.")
            self.recommendations.append("Validate that the provided path points to the SemanticModel/definition directory.")
            return self._build_result([], [], [], 0, 0)

        self._expression_bodies = {
            o["name"]: _strip_m_comments(o["body"]) for o in objects if o["object_kind"] == "expression"
        }
        self._known_names = {o["name"] for o in objects}
        for name, body in self._expression_bodies.items():
            value = self._eval_text(body)
            if value is not None:
                self._text_values[name] = value
        for obj in objects:
            if obj["object_kind"] == "expression" and self.is_parameter(obj):
                literal = self._clean_text(re.sub(r"\s+meta\s*\[.*$", "", obj["body"], flags=re.DOTALL))
                type_match = re.search(r'\bType\s*=\s*"(\w+)"', obj["body"])
                self.parameter_values[obj["name"]] = {
                    "value": self._text_values.get(obj["name"], literal),
                    "literal": literal,
                    "type": type_match.group(1) if type_match else None,
                }

        datasources: List[Dict[str, Any]] = []
        parameters: List[Dict[str, Any]] = []
        text_expressions: List[str] = []
        skipped_calculated = 0

        for obj in objects:
            if obj["kind"] in SKIPPED_PARTITION_KINDS:
                skipped_calculated += 1
                continue

            if obj["object_kind"] == "expression":
                if obj["name"] in self.parameter_values:
                    param = self.parameter_values[obj["name"]]
                    parameters.append({"name": obj["name"], "value": param["value"], "type": param["type"]})
                    continue
                if obj["name"] in self._text_values:
                    text_expressions.append(obj["name"])
                    continue

            datasources.extend(self._analyze_object(obj))

        datasources.sort(key=lambda d: (d["category"], d["type"], d["name"].lower()))
        self._analyze_quality(datasources)

        used_by: Dict[str, List[str]] = {}
        for obj in objects:
            if obj["kind"] in SKIPPED_PARTITION_KINDS or obj["name"] in self.parameter_values:
                continue
            for name in self.parameters_in(obj["body"], obj["name"], direct_only=True):
                used_by.setdefault(name, []).append(obj["name"])
        for param in parameters:
            param["used_by"] = _unique(used_by.get(param["name"], []))

        return self._build_result(datasources, parameters, text_expressions, skipped_calculated, len(objects))

    # -------------------------------------------------------------------------
    # TMDL reading
    # -------------------------------------------------------------------------

    def _collect_objects(self) -> List[Dict[str, Any]]:
        objects: List[Dict[str, Any]] = []

        expressions_file = self.tmdl_dir / "expressions.tmdl"
        if expressions_file.exists():
            objects.extend(self._parse_expressions_file(expressions_file))

        tables_dir = self.tmdl_dir / "tables"
        if tables_dir.exists():
            for file_path in sorted(tables_dir.glob("*.tmdl")):
                objects.extend(self._parse_table_file(file_path))

        return objects

    def _parse_expressions_file(self, file_path: Path) -> List[Dict[str, Any]]:
        lines = self._safe_read(file_path).splitlines()
        objects, i = [], 0

        while i < len(lines):
            header = EXPRESSION_HEADER_RE.match(lines[i])
            if not header:
                i += 1
                continue

            end = self._block_end(lines, i + 1, 0)
            block = lines[i + 1:end]
            props = self._read_props(block, 1)

            objects.append({
                "name": _unquote_tmdl_name(header.group(1)),
                "object_kind": "expression",
                "kind": "m",
                "partition": None,
                "mode": None,
                "query_group": props.get("queryGroup"),
                "result_type": props.get("PBI_ResultType"),
                "line": i + 1,
                "path": file_path,
                "body": self._read_value(header.group(2), block, 1),
            })
            i = end

        return objects

    def _parse_table_file(self, file_path: Path) -> List[Dict[str, Any]]:
        lines = self._safe_read(file_path).splitlines()
        objects, table_name, i = [], None, 0

        while i < len(lines):
            line = lines[i]

            table_header = TABLE_HEADER_RE.match(line)
            if table_header:
                table_name = _unquote_tmdl_name(table_header.group(1))
                i += 1
                continue

            partition_header = PARTITION_HEADER_RE.match(line)
            if not partition_header or _indent(line) != 1:
                i += 1
                continue

            end = self._block_end(lines, i + 1, 1)
            block = lines[i + 1:end]
            props = self._read_props(block, 2)
            for key, value in self._read_props(block, 3).items():
                if key in ("entityName", "schemaName", "expressionSource"):
                    props.setdefault(key, value)
            partition_name = _unquote_tmdl_name(partition_header.group(1))

            body = ""
            for k, block_line in enumerate(block):
                source_line = SOURCE_LINE_RE.match(block_line)
                if source_line and _indent(block_line) == 2:
                    body = self._read_value(source_line.group(1), block[k + 1:], 2)
                    break

            objects.append({
                "name": table_name or partition_name,
                "object_kind": "table",
                "kind": partition_header.group(2).lower(),
                "partition": partition_name,
                "mode": props.get("mode"),
                "query_group": props.get("queryGroup"),
                "entity_name": props.get("entityName"),
                "schema_name": props.get("schemaName"),
                "expression_source": props.get("expressionSource"),
                "path": file_path,
                "line": i + 1,
                "body": body,
            })
            i = end

        return objects

    @staticmethod
    def _block_end(lines: List[str], start: int, header_indent: int) -> int:
        j = start
        while j < len(lines) and (not lines[j].strip() or _indent(lines[j]) > header_indent):
            j += 1
        return j

    @staticmethod
    def _read_value(inline: str, block: List[str], stop_indent: int) -> str:
        inline = inline.strip()

        if inline.startswith("```"):
            out = []
            for line in block:
                if line.strip().startswith("```"):
                    break
                out.append(line)
            return "\n".join(out).strip()

        if inline:
            return inline

        out = []
        for line in block:
            if line.strip() and _indent(line) <= stop_indent:
                break
            out.append(line)
        return "\n".join(out).strip()

    @staticmethod
    def _read_props(block: List[str], prop_indent: int) -> Dict[str, str]:
        props: Dict[str, str] = {}
        for line in block:
            if not line.strip() or _indent(line) != prop_indent:
                continue
            text = line.strip()
            annotation = re.match(r"annotation\s+(\w+)\s*=\s*(.*)$", text)
            if annotation:
                props[annotation.group(1)] = annotation.group(2).strip()
                continue
            prop = re.match(r"(\w+)\s*:\s*(.*)$", text)
            if prop:
                props[prop.group(1)] = _unquote_tmdl_name(prop.group(2))
        return props

    @staticmethod
    def _safe_read(file_path: Path) -> str:
        try:
            return file_path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            return file_path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return ""

    # -------------------------------------------------------------------------
    # M evaluation (text values only: parameters, SQL strings, paths)
    # -------------------------------------------------------------------------

    @staticmethod
    def _parse_let(expr: str) -> Optional[Tuple[Dict[str, str], str]]:
        if not re.match(r"\s*let\b", expr):
            return None

        masked = re.sub(r'"(?:[^"]|"")*"', lambda m: '"' + " " * (len(m.group(0)) - 2) + '"', expr)
        in_matches = list(re.finditer(r"\bin\b", masked))
        if not in_matches:
            return None

        let_end = re.match(r"\s*let\b", expr).end()
        in_match = in_matches[-1]
        steps: Dict[str, str] = {}

        for step in _split_top_level(expr[let_end:in_match.start()]):
            assignment = re.match(r'(#"(?:[^"]|"")*"|[A-Za-z_][\w.]*)\s*=\s*(.*)$', step, re.DOTALL)
            if assignment:
                name = _identifier_name(assignment.group(1))
                if name:
                    steps[name] = assignment.group(2).strip()

        return steps, expr[in_match.end():].strip()

    def _eval_text(self, expr: str, local: Optional[Dict[str, str]] = None, depth: int = 0) -> Optional[str]:
        if depth > 10 or not expr:
            return None

        expr = re.sub(r"\s+meta\s*\[[^\]]*\]\s*$", "", expr.strip())

        let_parts = self._parse_let(expr)
        if let_parts is not None:
            steps, result = let_parts
            return self._eval_text(result, steps, depth + 1)

        values = []
        for part in _split_top_level(expr, "&"):
            if _is_string_literal(part):
                values.append(_decode_m_string(part))
                continue

            name = _identifier_name(part)
            if name is None:
                return None
            if local and name in local:
                value = self._eval_text(local[name], local, depth + 1)
            elif name in self._text_values:
                value = self._text_values[name]
            elif name in self._expression_bodies:
                value = self._eval_text(self._expression_bodies[name], None, depth + 1)
            else:
                return None

            if value is None:
                return None
            values.append(value)

        return "".join(values)

    def _parse_record(self, text: str, local: Dict[str, str]) -> Dict[str, Optional[str]]:
        text = text.strip()
        if not (text.startswith("[") and text.endswith("]")):
            return {}

        record: Dict[str, Optional[str]] = {}
        for field in _split_top_level(text[1:-1]):
            if "=" in field:
                key, value = field.split("=", 1)
                record[key.strip()] = self._eval_text(value, local)
        return record

    def _native_queries(self, body: str, local: Dict[str, str]) -> List[Tuple[int, int, Optional[str], Optional[str]]]:
        """(start, end, sql, referenced expression) for every Value.NativeQuery call."""
        queries = []
        for match in NATIVE_QUERY_RE.finditer(body):
            args, end = _group_args(body, match.end() - 1)
            if len(args) < 2:
                continue
            ref = _identifier_name(args[1])
            queries.append((
                match.start(),
                end,
                self._eval_text(args[1], local),
                ref if ref in self._expression_bodies else None,
            ))
        return queries

    # -------------------------------------------------------------------------
    # Source detection
    # -------------------------------------------------------------------------

    # -------------------------------------------------------------------------
    # Parameters
    # -------------------------------------------------------------------------

    @staticmethod
    def is_parameter(obj: Dict[str, Any]) -> bool:
        return bool(re.search(r"IsParameterQuery\s*=\s*true", obj.get("body", ""), re.IGNORECASE))

    def _identifier_tokens(self, body: str):
        """(match, name) for identifiers outside string literals and record field names."""
        for match in M_TOKEN_RE.finditer(body):
            token = match.group(0)
            if token.startswith('"'):
                continue
            name = _identifier_name(token)
            if not name:
                continue
            j = match.start() - 1
            while j >= 0 and body[j].isspace():
                j -= 1
            before = body[j] if j >= 0 else ""
            after = body[match.end():].lstrip()[:2]
            if before == "[" or (before == "," and after.startswith("=") and after != "=>"):
                continue
            yield match, name

    def parameters_in(self, body: str, own_name: str = "", direct_only: bool = False,
                      _seen: Optional[Set[str]] = None) -> List[str]:
        """Parameters used by an M body; follows text expressions (e.g. SQL built from parameters)."""
        seen = _seen if _seen is not None else {own_name}
        body = _strip_m_comments(body or "")
        let_parts = self._parse_let(body)
        local = let_parts[0] if let_parts else {}
        found: List[str] = []
        for _, name in self._identifier_tokens(body):
            if name in local or name in seen:
                continue
            if name in self.parameter_values:
                found.append(name)
            elif not direct_only and name in self._text_values and name in self._expression_bodies:
                seen.add(name)
                found.extend(self.parameters_in(self._expression_bodies[name], name, False, seen))
        return _unique(found)

    def resolve_parameters(self, body: str) -> str:
        """Body with every parameter identifier replaced by its current literal value."""
        body = _strip_m_comments(body or "")
        let_parts = self._parse_let(body)
        local = let_parts[0] if let_parts else {}
        out, last = [], 0
        for match, name in self._identifier_tokens(body):
            if name in self.parameter_values and name not in local:
                out.append(body[last:match.start()])
                out.append(self.parameter_values[name]["literal"])
                last = match.end()
        out.append(body[last:])
        return "".join(out)

    def native_sql(self, body: str) -> List[str]:
        """Fully resolved SQL text of every Value.NativeQuery call (parameters and text expressions substituted)."""
        body = _strip_m_comments(body or "")
        let_parts = self._parse_let(body)
        local = let_parts[0] if let_parts else {}
        return [sql for _, _, sql, _ in self._native_queries(body, local) if sql]

    def _analyze_object(self, obj: Dict[str, Any]) -> List[Dict[str, Any]]:
        if obj["kind"] == "entity":
            raw_sources, deps = self._entity_sources(obj)
        else:
            raw_sources, deps = self._detect_sources(obj["body"], obj["name"])
        used = self.parameters_in(obj["body"], obj["name"])
        parameters_used = [{"name": n, "value": self.parameter_values[n]["value"]} for n in used]
        resolved = self._truncate_definition(self.resolve_parameters(obj["body"]), 1500) if used else None
        native_sql = [self._clean_text(s)[:2000] for s in self.native_sql(obj["body"])]

        entries, seen = [], set()
        for raw in raw_sources:
            attributes = {k: v for k, v in raw["attributes"].items() if v not in (None, "", [])}
            key = json.dumps([raw["type"], raw["connector"], attributes], sort_keys=True, default=str)
            if key in seen:
                continue
            seen.add(key)

            entries.append({
                "id": hashlib.md5(f"{obj['name']}|{obj.get('partition')}|{key}".encode("utf-8")).hexdigest()[:12],
                "name": obj["name"],
                "object_kind": obj["object_kind"],
                "partition": obj.get("partition"),
                "mode": obj.get("mode"),
                "query_group": obj.get("query_group"),
                "source_file": self._relative_path(obj["path"]),
                "type": raw["type"],
                "category": raw["category"],
                "connector": raw["connector"],
                "attributes": attributes,
                "depends_on": deps,
                "parameters_used": parameters_used,
                "native_sql": native_sql,
                "definition": self._truncate_definition(obj["body"]),
                "resolved_definition": resolved,
            })

        return entries

    def _detect_sources(self, body: str, own_name: str) -> Tuple[List[Dict[str, Any]], List[str]]:
        body = _strip_m_comments(body)
        let_parts = self._parse_let(body)
        local = let_parts[0] if let_parts else {}
        natives = self._native_queries(body, local)

        sources = (
            self._databricks_sources(body, local, natives)
            + self._database_sources(body, local, natives)
            + self._file_sources(body, local)
            + self._power_query_tables(body)
        )
        deps = self._references(body, own_name, local)

        if not sources:
            sources.append({
                "type": "Query Reference" if deps else "Unknown",
                "category": "reference" if deps else "unknown",
                "connector": None,
                "attributes": {"references": deps},
            })

        return sources, deps

    def _entity_sources(self, obj: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[str]]:
        expression_source = obj.get("expression_source")
        connection: Dict[str, Any] = {}
        if expression_source in self._expression_bodies:
            upstream, _ = self._detect_sources(self._expression_bodies[expression_source], expression_source)
            connection = upstream[0]["attributes"] if upstream else {}

        return [{
            "type": "Direct Lake Entity",
            "category": "database",
            "connector": "entity",
            "attributes": {
                "entity": obj.get("entity_name"),
                "schema": obj.get("schema_name"),
                "expression_source": expression_source,
                "connection": connection or None,
            },
        }], [expression_source] if expression_source else []

    @staticmethod
    def _navigation(body: str) -> Dict[str, List[str]]:
        nav: Dict[str, List[str]] = {}
        for name, kind in NAV_NAME_KIND_RE.findall(body):
            nav.setdefault(kind, []).append(name.replace('""', '"'))
        return {kind: _unique(names) for kind, names in nav.items()}

    @staticmethod
    def _qualify_tables(
        refs: List[Tuple[Optional[str], Optional[str], str]],
        catalog: Optional[str],
        default_schema: Optional[str],
    ) -> Tuple[List[str], List[str]]:
        tables, schemas = [], []
        for ref_catalog, ref_schema, table in refs:
            schema = ref_schema or default_schema
            tables.append(".".join(p for p in (ref_catalog or catalog, schema, table) if p))
            if schema:
                schemas.append(schema)
        if default_schema:
            schemas.append(default_schema)
        return _unique(tables), _unique(schemas)

    def _databricks_sources(self, body, local, natives) -> List[Dict[str, Any]]:
        sources = []
        nav = self._navigation(body)

        for match in DATABRICKS_RE.finditer(body):
            args, _ = _group_args(body, match.end() - 1)
            host = self._eval_text(args[0], local) if args else None
            http_path = self._eval_text(args[1], local) if len(args) > 1 else None
            options = self._parse_record(args[2], local) if len(args) > 2 else {}

            catalog = (nav.get("Database") or [None])[0] or options.get("Catalog")
            default_schema = (nav.get("Schema") or [None])[0] or options.get("Database")
            queries = [(sql, ref) for start, end, sql, ref in natives if start < match.start() < end]

            refs = [(None, None, t) for t in nav.get("Table", []) + nav.get("View", [])]
            for sql, _ in queries:
                refs.extend(_sql_tables(sql or ""))
            tables, schemas = self._qualify_tables(refs, catalog, default_schema)

            warehouse = re.search(r"/warehouses/([\w-]+)", http_path or "")
            sources.append({
                "type": "Databricks",
                "category": "database",
                "connector": match.group(1),
                "attributes": {
                    "host": host,
                    "http_path": http_path,
                    "warehouse_id": warehouse.group(1) if warehouse else None,
                    "catalog": catalog,
                    "schemas": schemas,
                    "tables": tables,
                    "native_query": bool(queries),
                    "query_expression": next((ref for _, ref in queries if ref), None),
                    "host_parameterized": bool(args) and not _is_string_literal(args[0]),
                },
            })

        return sources

    def _database_sources(self, body, local, natives) -> List[Dict[str, Any]]:
        sources = []

        for match in DATABASE_RE.finditer(body):
            connector = match.group(1)
            args, _ = _group_args(body, match.end() - 1)
            positional = [a for a in args if not a.startswith("[")]
            options = self._parse_record(args[-1], local) if args and args[-1].startswith("[") else {}

            server = self._eval_text(positional[0], local) if positional else None
            database = self._eval_text(positional[1], local) if len(positional) > 1 else None

            queries = [(sql, ref) for start, end, sql, ref in natives if start < match.start() < end]
            if options.get("Query"):
                queries.append((options["Query"], None))

            refs = [(None, schema or None, item) for schema, item, _ in NAV_ITEM_RE.findall(body) if schema]
            for sql, _ in queries:
                refs.extend(_sql_tables(sql or ""))
            tables, schemas = self._qualify_tables(refs, None, None)

            source_type = DATABASE_CONNECTORS[connector]
            if server and "fabric.microsoft.com" in server.lower():
                source_type = "Fabric SQL Endpoint"

            sources.append({
                "type": source_type,
                "category": "database",
                "connector": connector,
                "attributes": {
                    "server": server,
                    "database": database,
                    "schemas": schemas,
                    "tables": tables,
                    "native_query": bool(queries),
                    "query_expression": next((ref for _, ref in queries if ref), None),
                },
            })

        return sources

    def _file_sources(self, body, local) -> List[Dict[str, Any]]:
        sources = []

        for match in FILE_ACCESS_RE.finditer(body):
            connector = match.group(1)
            args, _ = _group_args(body, match.end() - 1)
            raw_path = self._eval_text(args[0], local) if args else None
            options = self._parse_record(args[1], local) if len(args) > 1 else {}
            if raw_path and options.get("RelativePath"):
                raw_path = raw_path.rstrip("/") + "/" + options["RelativePath"].lstrip("/")

            wrapper = re.search(r"([A-Za-z]+\.[A-Za-z]+)\s*\(\s*$", body[max(0, match.start() - 120):match.start()])
            wrapper_fn = wrapper.group(1) if wrapper else None

            path = unquote(raw_path) if raw_path else None
            is_url = bool(path and re.match(r"https?://", path, re.IGNORECASE))
            location_path = (urlparse(path).path if is_url else path or "").rstrip("/\\")
            file_name = re.split(r"[\\/]", location_path)[-1] if location_path else None
            ext_match = re.search(r"\.([A-Za-z0-9]{2,7})$", file_name or "")
            extension = ext_match.group(1).lower() if ext_match else None
            file_format = EXTENSION_FORMATS.get(extension or "") or FILE_FORMAT_FUNCTIONS.get(wrapper_fn or "")

            if connector.startswith("SharePoint.") or (path and "sharepoint.com" in path.lower()):
                location = "SharePoint"
            elif connector.startswith("AzureStorage."):
                location = "Azure Storage"
            elif connector.startswith(("File.", "Folder.")):
                location = "Local/Network"
            else:
                location = "Web"

            site = re.match(r"(https?://[^/]+/(?:sites|teams)/[^/]+)", path or "", re.IGNORECASE)
            attributes: Dict[str, Any] = {
                "location": location,
                "path": path,
                "site": site.group(1) if site else None,
            }

            if connector == "SharePoint.Tables":
                source_type, category = "SharePoint List", "web"
            elif connector in FOLDER_CONNECTORS:
                source_type, category = "Folder", "file"
                attributes["files"] = _unique(FILE_NAME_LITERAL_RE.findall(body))
                attributes["file_type"] = FILE_FORMAT_FUNCTIONS.get(wrapper_fn or "")
            elif file_format:
                source_type, category = file_format, "file"
                attributes["file_name"] = file_name
                attributes["file_type"] = extension or file_format.lower()
                if file_format == "Excel":
                    attributes["items"] = [
                        f"{item} ({kind})" if kind else item
                        for _, item, kind in NAV_ITEM_RE.findall(body)
                    ]
            else:
                source_type, category = "Web", "web"

            sources.append({
                "type": source_type,
                "category": category,
                "connector": connector,
                "attributes": attributes,
            })

        return sources

    def _power_query_tables(self, body: str) -> List[Dict[str, Any]]:
        sources = []

        for match in ENTER_DATA_RE.finditer(body):
            sources.append({
                "type": "Power Query - Enter Data",
                "category": "power_query",
                "connector": "Table.FromRows",
                "attributes": {
                    "created_in": "Power Query",
                    "method": "Enter Data (embedded compressed JSON)",
                    "columns": self._type_table_columns(body[match.end():match.end() + 2000]),
                    "row_count": self._enter_data_row_count(match.group(1)),
                },
            })

        for match in HASH_TABLE_RE.finditer(body):
            args, _ = _group_args(body, match.end() - 1)
            columns: List[str] = []
            row_count = None
            if args and args[0].startswith("{"):
                columns = [_decode_m_string(a) for a in _group_args(args[0], 0)[0] if _is_string_literal(a)]
            elif args:
                columns = self._type_table_columns(args[0])
            if len(args) > 1 and args[1].startswith("{"):
                row_count = len(_group_args(args[1], 0)[0])

            sources.append({
                "type": "Power Query - #table",
                "category": "power_query",
                "connector": "#table",
                "attributes": {
                    "created_in": "Power Query",
                    "method": "#table literal",
                    "columns": columns,
                    "row_count": row_count,
                },
            })

        return sources

    @staticmethod
    def _type_table_columns(text: str) -> List[str]:
        match = re.search(r"type\s+table\s*\[", text)
        if not match:
            return []
        fields, _ = _group_args(text, match.end() - 1)
        columns = []
        for field in fields:
            name = field.split("=", 1)[0].strip()
            columns.append(_identifier_name(name) or name)
        return columns

    @staticmethod
    def _enter_data_row_count(encoded: str) -> Optional[int]:
        try:
            rows = json.loads(zlib.decompress(base64.b64decode(encoded), -15).decode("utf-8"))
            return len(rows) if isinstance(rows, list) else None
        except Exception:
            return None

    def _references(self, body: str, own_name: str, local: Dict[str, str]) -> List[str]:
        """Other model queries (tables/expressions) referenced by this M body."""
        deps = []
        for match in M_TOKEN_RE.finditer(body):
            token = match.group(0)
            if token.startswith('"'):
                continue
            name = _identifier_name(token)
            if not name or name == own_name or name in local or name not in self._known_names:
                continue

            j = match.start() - 1
            while j >= 0 and body[j].isspace():
                j -= 1
            before = body[j] if j >= 0 else ""
            after = body[match.end():].lstrip()[:2]
            # Record field names: [Field = ...] / , Field = ...
            if before == "[" or (before == "," and after.startswith("=") and after != "=>"):
                continue

            deps.append(name)
        return _unique(deps)

    # -------------------------------------------------------------------------
    # Quality analysis and output
    # -------------------------------------------------------------------------

    def _analyze_quality(self, datasources: List[Dict[str, Any]]) -> None:
        if not datasources:
            self.issues.append("No source tables or files were detected.")
            self.recommendations.append("Review expressions.tmdl and table partitions to confirm where sources are defined.")
            return

        databricks = [d for d in datasources if d["type"] == "Databricks"]
        catalogs = sorted({d["attributes"].get("catalog") for d in databricks} - {None})
        if len(catalogs) > 1:
            self.issues.append(f"Databricks sources point to different catalogs: {', '.join(catalogs)}.")
            self.recommendations.append("Confirm that mixing catalogs (e.g. dev and prod) is intentional; parameterize the catalog.")

        hardcoded = [d for d in databricks if not d["attributes"].get("host_parameterized")]
        if hardcoded:
            self.recommendations.append(
                f"{len(hardcoded)} Databricks source(s) hardcode host/HTTP path; use Power Query parameters to switch environments."
            )

        power_query = [d for d in datasources if d["category"] == "power_query"]
        if power_query:
            self.recommendations.append(
                f"{len(power_query)} table(s) are created inside Power Query (Enter Data/#table); "
                "confirm they are intentionally maintained in the model."
            )

        if any(d["attributes"].get("location") == "SharePoint" for d in datasources):
            self.recommendations.append("SharePoint files detected; confirm paths are stable and accessible from the refresh environment.")

        unknown = [d for d in datasources if d["category"] == "unknown"]
        if unknown:
            self.issues.append(f"{len(unknown)} M object(s) without a recognizable source: {', '.join(d['name'] for d in unknown)}.")

    def _build_result(
        self,
        datasources: List[Dict[str, Any]],
        parameters: List[Dict[str, Any]],
        text_expressions: List[str],
        skipped_calculated: int,
        objects_analyzed: int,
    ) -> Dict[str, Any]:
        databricks = [d["attributes"] for d in datasources if d["type"] == "Databricks"]

        return {
            "datasources": datasources,
            "parameters": parameters,
            "text_expressions": text_expressions,
            "summary": {
                "total_datasources": len(datasources),
                "objects_analyzed": objects_analyzed,
                "calculated_tables_skipped": skipped_calculated,
                "type_distribution": dict(Counter(d["type"] for d in datasources)),
                "category_distribution": dict(Counter(d["category"] for d in datasources)),
                "databricks_connections": [
                    {"host": host, "http_path": http_path}
                    for host, http_path in _unique([(a.get("host"), a.get("http_path")) for a in databricks])
                ],
                "databricks_catalogs": sorted({a["catalog"] for a in databricks if a.get("catalog")}),
                "databricks_schemas": sorted({s for a in databricks for s in a.get("schemas", [])}),
                "databricks_tables": sorted({t for a in databricks for t in a.get("tables", [])}),
                "files": sorted({
                    d["attributes"]["path"] for d in datasources
                    if d["category"] == "file" and d["attributes"].get("path")
                }),
                "power_query_tables": sorted({d["name"] for d in datasources if d["category"] == "power_query"}),
            },
            "issues": _unique(self.issues),
            "recommendations": _unique(self.recommendations),
        }

    @staticmethod
    def _truncate_definition(definition: str, max_length: int = 300) -> str:
        definition = DataSourceParser._clean_text(definition)
        return definition[:max_length] + "..." if len(definition) > max_length else definition

    @staticmethod
    def _clean_text(text: str) -> str:
        return re.sub(r"\s+", " ", text or "").strip()

    def _relative_path(self, file_path: Path) -> str:
        try:
            return str(file_path.relative_to(self.tmdl_dir))
        except ValueError:
            return str(file_path)


def parse_datasources(tmdl_dir: str, output_file: str = None) -> Dict[str, Any]:
    """
    Main function to parse Power BI data sources.
    """
    parser = DataSourceParser(tmdl_dir)
    result = parser.parse()

    if output_file:
        output_path = Path(output_file)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)

    return result


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: python parse_datasources.py <tmdl_dir> [output_file]")
        sys.exit(1)

    tmdl_dir = sys.argv[1]
    output_file = sys.argv[2] if len(sys.argv) > 2 else "datasources.json"

    result = parse_datasources(tmdl_dir, output_file)

    total = result.get("summary", {}).get("total_datasources", 0)
    print(f"✓ Parsed {total} data sources")

    if result.get("issues"):
        print(f"⚠ Issues detected: {len(result['issues'])}")
