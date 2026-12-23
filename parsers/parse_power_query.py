#!/usr/bin/env python3
"""
Structural analysis of the Power Query (M) code of a semantic model.

For every M query (expressions.tmdl and table partitions) it reports:

- Role: loaded into a table, staging (not loaded), function, parameter or text value.
- Applied steps (name and main function), references to other queries and parameters used.
- Query folding risks: steps that stop the remaining steps from being sent to the source.
- Column origins of loaded queries (renamed, added, expanded from a merge).

The analysis reads the M text only; it does not execute queries or contact sources.

Outputs:
- power_query.json
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from parsers.parse_datasources import (
    SKIPPED_PARTITION_KINDS,
    DataSourceParser,
    _group_args,
    _identifier_name,
    _is_string_literal,
    _decode_m_string,
    _strip_m_comments,
    _unique,
)
from parsers.tmdl_reader import relative_path

FUNC_CALL_RE = re.compile(r"\b([A-Z][A-Za-z0-9]*(?:\.[A-Z][A-Za-z0-9]*)+)\s*\(")
CALL_RE = re.compile(r'(#"(?:[^"]|"")*"|[A-Za-z_][\w.]*)\s*\(')
FUNCTION_DEF_RE = re.compile(r"^\s*\(([^()]*)\)\s*(?:as\s+[\w.]+\s*)?=>")
STRING_RE = re.compile(r'"(?:[^"]|"")*"')
PAIR_RE = re.compile(r'\{\s*"((?:[^"]|"")*)"\s*,\s*"((?:[^"]|"")*)"\s*\}')
FIELD_REF_RE = re.compile(r'\[\s*(#"(?:[^"]|"")*"|[^\[\]=,"]+?)\s*\]')

BUFFER_FUNCS = {"Table.Buffer", "List.Buffer", "Binary.Buffer"}
MERGE_FUNCS = {"Table.Combine", "Table.NestedJoin", "Table.Join", "Table.FuzzyNestedJoin", "Table.FuzzyJoin"}
MANY_STEPS = 30

ROLE_LABELS = {
    "loaded": "Loaded into a table",
    "staging": "Not loaded (staging query, enableLoad = false)",
    "function": "Function",
    "parameter": "Parameter",
    "text": "Text value (e.g. SQL statement)",
}

FINDINGS = {
    "PQ001": {"name": "Buffer step on a foldable source", "severity": "WARNING",
              "fix": "Remove Table.Buffer/List.Buffer unless it is required; it loads the data in memory and "
                     "every later step runs in the mashup engine instead of the source."},
    "PQ002": {"name": "Added column calls a custom function or another query", "severity": "WARNING",
              "fix": "Compute the column in the source (SQL view) or replace the row-by-row call with a merge."},
    "PQ003": {"name": "Merge or append across different sources", "severity": "WARNING",
              "fix": "Combine the data in the source system, or keep both sides in the same source so the "
                     "join can be sent to it."},
    "PQ004": {"name": "Native SQL query without EnableFolding=true", "severity": "WARNING",
              "fix": "Add [EnableFolding=true] to Value.NativeQuery so later steps can still be sent to the source."},
    "PQ005": {"name": "Staging query not referenced by any query", "severity": "INFO",
              "fix": "Delete the query if it is no longer needed."},
    "PQ006": {"name": "Query with many applied steps", "severity": "INFO",
              "fix": "Move transformations to the source or split the query into staging queries."},
    "PQ007": {"name": "Loaded query referenced by other queries", "severity": "INFO",
              "fix": "Reference a staging query from both instead; a loaded query referenced by others is "
                     "evaluated once per reference during refresh."},
}

LIMITATIONS = [
    "Folding is assessed from the M text only; the real folding result depends on the connector and is shown "
    "by 'View Native Query' / Query Diagnostics in Power BI Desktop.",
    "Column origins follow Table.RenameColumns, Table.AddColumn, Table.DuplicateColumn, Table.CombineColumns and "
    "Table.ExpandTableColumn. Other steps keep the column name unchanged.",
    "Columns produced by native SQL (aliases, SELECT *) are not parsed; they are assumed to keep the source name.",
]


def _mask_strings(text: str) -> str:
    return STRING_RE.sub(lambda m: '"' + " " * (len(m.group(0)) - 2) + '"', text)


def _call_args(text: str, func: str) -> List[List[str]]:
    """Arguments of every call to ``func`` inside ``text``."""
    out = []
    masked = _mask_strings(text)
    for match in re.finditer(r"\b" + re.escape(func) + r"\s*\(", masked):
        args, _ = _group_args(text, match.end() - 1)
        out.append(args)
    return out


def _string_list(text: str) -> List[str]:
    text = (text or "").strip()
    if _is_string_literal(text):
        return [_decode_m_string(text)]
    if text.startswith("{"):
        items, _ = _group_args(text, 0)
        return [_decode_m_string(i) for i in items if _is_string_literal(i)]
    return []


def source_system_key(ds: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """(category, system id) of the system a datasource entry reads from. Used to compare sources."""
    a = ds.get("attributes", {}) or {}
    category = ds.get("category", "")
    if category == "reference" or category == "unknown":
        return None
    if ds.get("type") == "Databricks":
        return category, f"databricks|{a.get('host')}|{a.get('http_path')}"
    if ds.get("type") == "Direct Lake Entity":
        conn = a.get("connection") or {}
        return category, f"directlake|{a.get('expression_source')}|{conn.get('server') or conn.get('host')}"
    if category == "database":
        return category, f"{ds.get('type')}|{a.get('server')}|{a.get('database')}"
    if category in ("file", "web"):
        return category, f"{ds.get('type')}|{a.get('path')}"
    return category, f"{ds.get('type')}|{ds.get('name')}"


class PowerQueryAnalyzer:
    def __init__(self, tmdl_dir: str):
        self.parser = DataSourceParser(tmdl_dir)
        self.datasources = self.parser.parse()
        self.objects = [o for o in self.parser.objects if o["kind"] not in SKIPPED_PARTITION_KINDS]
        self.ds_by_object: Dict[Tuple[str, Optional[str]], List[dict]] = defaultdict(list)
        for ds in self.datasources["datasources"]:
            self.ds_by_object[(ds["name"], ds.get("partition"))].append(ds)
        self.by_name: Dict[str, List[dict]] = defaultdict(list)
        for o in self.objects:
            self.by_name[o["name"]].append(o)
        self.roles = {self._qid(o): self._role(o) for o in self.objects}
        self.functions = {o["name"] for o in self.objects if self.roles[self._qid(o)] == "function"}
        self._keys_cache: Dict[str, Set[Tuple[str, str]]] = {}

    # ------------------------------------------------------------------
    def _qid(self, obj: dict) -> str:
        if obj["object_kind"] == "table" and len(self.by_name.get(obj["name"], [])) > 1:
            return f"{obj['name']} [{obj['partition']}]"
        return obj["name"]

    def _role(self, obj: dict) -> str:
        if obj["object_kind"] == "table":
            return "loaded"
        if self.parser.is_parameter(obj):
            return "parameter"
        if obj["name"] in self.parser._text_values:
            return "text"
        body = _strip_m_comments(obj["body"])
        let_parts = self.parser._parse_let(body)
        result = let_parts[1] if let_parts else body
        if let_parts and let_parts[1] in let_parts[0]:
            result = let_parts[0][let_parts[1]]
        if FUNCTION_DEF_RE.match(result) or (obj.get("result_type") or "").lower() == "function":
            return "function"
        return "staging"

    def _role_of_name(self, name: str) -> Optional[str]:
        objs = self.by_name.get(name)
        return self.roles[self._qid(objs[0])] if objs else None

    def _own_keys(self, obj: dict) -> Set[Tuple[str, str]]:
        return {k for ds in self.ds_by_object.get((obj["name"], obj.get("partition")), [])
                if (k := source_system_key(ds))}

    def query_keys(self, name: str, seen: Optional[Set[str]] = None) -> Set[Tuple[str, str]]:
        """Source systems a query reads from, following references to other queries."""
        if name in self._keys_cache:
            return self._keys_cache[name]
        seen = seen or set()
        if name in seen:
            return set()
        seen.add(name)
        keys: Set[Tuple[str, str]] = set()
        for obj in self.by_name.get(name, []):
            keys |= self._own_keys(obj)
            for dep in self._query_refs(obj):
                keys |= self.query_keys(dep, seen)
        self._keys_cache[name] = keys
        return keys

    def _query_refs(self, obj: dict) -> List[str]:
        body = _strip_m_comments(obj["body"])
        let_parts = self.parser._parse_let(body)
        local = let_parts[0] if let_parts else {}
        deps = self.parser._references(body, obj["name"], local)
        if obj.get("expression_source"):
            deps.append(obj["expression_source"])
        return [d for d in _unique(deps) if self._role_of_name(d) in ("loaded", "staging", "function")]

    # ------------------------------------------------------------------
    def analyze(self) -> Dict[str, Any]:
        queries = [self._query(o) for o in self.objects]
        referenced_by: Dict[str, List[str]] = defaultdict(list)
        for q in queries:
            for dep in q["references"]:
                referenced_by[dep].append(q["name"])
        findings: List[dict] = []
        for q in queries:
            q["referenced_by"] = _unique(referenced_by.get(q["name"], []))
            if q["role"] == "staging" and not q["referenced_by"]:
                q["findings"].append(self._finding("PQ005", None, "Not loaded and not used by any other query."))
            if q["role"] == "loaded" and q["referenced_by"]:
                q["findings"].append(self._finding(
                    "PQ007", None, "Referenced by: " + ", ".join(q["referenced_by"][:8])))
            if q["step_count"] >= MANY_STEPS:
                q["findings"].append(self._finding("PQ006", None, f"{q['step_count']} applied steps."))
            for f in q["findings"]:
                findings.append({"query": q["name"], "table": q["table"], **f})

        edges = [{"from": dep, "to": q["name"]} for q in queries for dep in q["references"]]
        roles = Counter(q["role"] for q in queries)
        functions = Counter(f for q in queries for s in q["steps"] for f in s["functions"])
        analyzed = [q for q in queries if q["role"] in ("loaded", "staging")]
        return {
            "analysis_type": "structural",
            "role_labels": ROLE_LABELS,
            "finding_catalog": FINDINGS,
            "parameters": self.datasources.get("parameters", []),
            "queries": queries,
            "query_references": edges,
            "findings": findings,
            "summary": {
                "queries": len(queries),
                "queries_by_role": dict(roles),
                "foldable_queries": sum(1 for q in analyzed if q["foldable"]),
                "queries_with_folding_risks": len({f["query"] for f in findings if f["code"] in
                                                   ("PQ001", "PQ002", "PQ003", "PQ004")}),
                "total_steps": sum(q["step_count"] for q in analyzed),
                "max_steps": max((q["step_count"] for q in analyzed), default=0),
                "query_references": len(edges),
                "staging_not_referenced": sum(1 for f in findings if f["code"] == "PQ005"),
                "findings_by_code": dict(sorted(Counter(f["code"] for f in findings).items())),
                "top_functions": dict(functions.most_common(15)),
                "parameters": len(self.datasources.get("parameters", [])),
                "parameters_unused": [p["name"] for p in self.datasources.get("parameters", [])
                                      if not p.get("used_by")],
            },
            "limitations": LIMITATIONS,
        }

    @staticmethod
    def _finding(code: str, step: Optional[str], detail: str, severity: Optional[str] = None,
                 steps_after: Optional[int] = None) -> dict:
        out = {"code": code, "name": FINDINGS[code]["name"], "severity": severity or FINDINGS[code]["severity"],
               "step": step, "detail": detail}
        if steps_after is not None:
            out["steps_after"] = steps_after
        return out

    def _query(self, obj: dict) -> Dict[str, Any]:
        qid = self._qid(obj)
        role = self.roles[qid]
        body = _strip_m_comments(obj["body"])
        own = self.ds_by_object.get((obj["name"], obj.get("partition")), [])
        record: Dict[str, Any] = {
            "id": qid,
            "name": obj["name"],
            "object_kind": obj["object_kind"],
            "table": obj["name"] if obj["object_kind"] == "table" else None,
            "partition": obj.get("partition"),
            "partition_kind": obj["kind"],
            "mode": obj.get("mode"),
            "role": role,
            "loaded": role == "loaded",
            "query_group": obj.get("query_group"),
            "result_type": obj.get("result_type"),
            "source_file": relative_path(obj["path"], self.parser.tmdl_dir),
            "line": obj.get("line"),
            "source_types": _unique([d["type"] for d in own]),
            "steps": [],
            "step_count": 0,
            "references": [],
            "parameters_used": [],
            "text_expressions_used": [],
            "foldable": False,
            "findings": [],
            "column_origins": {},
        }
        if role in ("parameter", "text"):
            if role == "text":
                record["parameters_used"] = self.parser.parameters_in(obj["body"], obj["name"])
            return record

        let_parts = self.parser._parse_let(body)
        steps = let_parts[0] if let_parts else {"(expression)": body}
        local = steps if let_parts else {}
        deps = self.parser._references(body, obj["name"], local)
        record["references"] = self._query_refs(obj)
        record["parameters_used"] = self.parser.parameters_in(obj["body"], obj["name"])
        record["text_expressions_used"] = [d for d in deps if self._role_of_name(d) == "text"]
        keys = self.query_keys(obj["name"])
        record["foldable"] = any(k[0] == "database" for k in keys)
        record["source_systems"] = sorted(k[1] for k in keys)

        local_functions = {n for n, e in steps.items() if FUNCTION_DEF_RE.match(e)}
        names = list(steps)
        for i, (name, expr) in enumerate(steps.items()):
            masked = _mask_strings(expr)
            funcs = _unique(FUNC_CALL_RE.findall(masked))
            first = FUNC_CALL_RE.search(masked)
            record["steps"].append({"name": name, "operation": first.group(1) if first else "",
                                    "functions": funcs})
            if role == "function" or not record["foldable"]:
                continue
            after = len(names) - i - 1
            self._step_risks(record, name, expr, masked, funcs, after, steps, local_functions, obj)
        record["step_count"] = len(steps)
        if role == "loaded":
            record["column_origins"] = self._column_origins(steps)
        return record

    # ------------------------------------------------------------------
    # Folding risks
    # ------------------------------------------------------------------
    def _step_risks(self, record, name, expr, masked, funcs, after, steps, local_functions, obj) -> None:
        tail = f" {after} later step(s) run in the Power Query engine." if after else ""
        for f in sorted(set(funcs) & BUFFER_FUNCS):
            record["findings"].append(self._finding("PQ001", name, f"{f} in step '{name}'.{tail}", steps_after=after))

        if "Table.AddColumn" in funcs:
            custom = set()
            for m in CALL_RE.finditer(masked):
                called = _identifier_name(m.group(1))
                if called in self.functions or called in local_functions or (called or "").startswith("Function.Invoke"):
                    custom.add(called)
            for _, token in self.parser._identifier_tokens(expr):
                if token != obj["name"] and self._role_of_name(token) in ("loaded", "staging"):
                    custom.add(token)
            if custom:
                record["findings"].append(self._finding(
                    "PQ002", name, f"Row-by-row call to {', '.join(sorted(custom))} in step '{name}'.{tail}",
                    steps_after=after))

        for func in sorted(set(funcs) & MERGE_FUNCS):
            for args in _call_args(expr, func):
                sides = [args[0]] if func == "Table.Combine" else [a for k, a in enumerate(args[:3]) if k in (0, 2)]
                key_sets = []
                for side in sides:
                    for ident in self._side_identifiers(side):
                        key_sets.append((ident, self._identifier_keys(ident, steps, obj)))
                key_sets = [(i, k) for i, k in key_sets if k]
                distinct = {frozenset(k) for _, k in key_sets}
                if len(distinct) > 1 and any(c == "database" for _, k in key_sets for c, _ in k):
                    labels = [f"{i} ({', '.join(sorted({c for c, _ in k}))})" for i, k in key_sets]
                    record["findings"].append(self._finding(
                        "PQ003", name, f"{func} in step '{name}' combines {' + '.join(labels)}.{tail}",
                        steps_after=after))

        for args in _call_args(expr, "Value.NativeQuery"):
            options = args[3] if len(args) > 3 else ""
            if not re.search(r"EnableFolding\s*=\s*true", options, re.IGNORECASE):
                record["findings"].append(self._finding(
                    "PQ004", name, f"Value.NativeQuery in step '{name}' has no [EnableFolding=true].{tail}",
                    severity="WARNING" if after else "INFO", steps_after=after))

    @staticmethod
    def _side_identifiers(text: str) -> List[str]:
        text = text.strip()
        if text.startswith("{"):
            items, _ = _group_args(text, 0)
        else:
            items = [text]
        return [n for n in (_identifier_name(i) for i in items) if n]

    def _identifier_keys(self, ident: str, steps: Dict[str, str], obj: dict,
                         seen: Optional[Set[str]] = None) -> Set[Tuple[str, str]]:
        seen = seen if seen is not None else set()
        if ident in seen:
            return set()
        seen.add(ident)
        if ident in steps:
            expr = steps[ident]
            keys: Set[Tuple[str, str]] = set()
            refs = [n for _, n in self.parser._identifier_tokens(expr)]
            for ref in refs:
                if ref in steps:
                    keys |= self._identifier_keys(ref, steps, obj, seen)
                elif self._role_of_name(ref) in ("loaded", "staging") and ref != obj["name"]:
                    keys |= self.query_keys(ref)
            if not keys and not any(r in steps for r in refs):
                keys = self._own_keys(obj)
            return keys
        if self._role_of_name(ident) in ("loaded", "staging"):
            return self.query_keys(ident)
        return set()

    # ------------------------------------------------------------------
    # Column origins
    # ------------------------------------------------------------------
    def _column_origins(self, steps: Dict[str, str]) -> Dict[str, dict]:
        origins: Dict[str, dict] = {}
        nested: Dict[str, str] = {}

        def origin(col: str) -> dict:
            return origins.get(col, {"kind": "source", "from": [col]})

        for expr in steps.values():
            for args in _call_args(expr, "Table.NestedJoin") + _call_args(expr, "Table.FuzzyNestedJoin"):
                if len(args) > 4 and _is_string_literal(args[4]):
                    q = _identifier_name(args[2])
                    if q:
                        nested[_decode_m_string(args[4])] = q
            for args in _call_args(expr, "Table.RenameColumns"):
                if len(args) > 1:
                    for old, new in PAIR_RE.findall(args[1]):
                        old, new = old.replace('""', '"'), new.replace('""', '"')
                        src = origins.pop(old, None) or {"kind": "renamed", "from": [old]}
                        origins[new] = dict(src, kind="renamed" if src["kind"] == "source" else src["kind"])
            for args in _call_args(expr, "Table.DuplicateColumn"):
                if len(args) > 2 and _is_string_literal(args[1]) and _is_string_literal(args[2]):
                    origins[_decode_m_string(args[2])] = dict(origin(_decode_m_string(args[1])))
            for args in _call_args(expr, "Table.AddColumn"):
                if len(args) > 2 and _is_string_literal(args[1]):
                    refs = _unique([_identifier_name(r) or r.strip() for r in FIELD_REF_RE.findall(args[2])])
                    queries = [n for _, n in self.parser._identifier_tokens(args[2])
                               if self._role_of_name(n) in ("loaded", "staging")]
                    sources = _unique([s for r in refs for s in origin(r)["from"]])
                    origins[_decode_m_string(args[1])] = {"kind": "derived" if refs else "constant",
                                                          "from": sources, "queries": _unique(queries)}
            for func in ("Table.CombineColumns", "Table.MergeColumns"):
                for args in _call_args(expr, func):
                    cols = _string_list(args[1]) if len(args) > 1 else []
                    new = next((_decode_m_string(a) for a in reversed(args[2:]) if _is_string_literal(a)), None)
                    if cols and new:
                        origins[new] = {"kind": "derived",
                                        "from": _unique([s for c in cols for s in origin(c)["from"]])}
            for args in _call_args(expr, "Table.ExpandTableColumn"):
                if len(args) > 2 and _is_string_literal(args[1]):
                    col = _decode_m_string(args[1])
                    inner = _string_list(args[2])
                    renamed = _string_list(args[3]) if len(args) > 3 else []
                    for k, c in enumerate(inner):
                        new = renamed[k] if k < len(renamed) else c
                        origins[new] = {"kind": "expanded", "from": [c], "query": nested.get(col)}
        return {k: v for k, v in origins.items() if not (v["kind"] == "source")}


def parse_power_query(tmdl_dir: str, output_file: Optional[str] = None) -> Dict[str, Any]:
    result = PowerQueryAnalyzer(tmdl_dir).analyze()
    if output_file:
        out = Path(output_file)
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
    return result
