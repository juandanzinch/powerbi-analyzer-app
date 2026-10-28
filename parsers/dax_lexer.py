"""
DAX lexer, lightweight parser and structural analyzer.

Replaces regex-based extraction of DAX references. Handles:
  * comments (-- , // and /* */), which are ignored
  * string literals ("..." with "" escape) — brackets inside strings are not references
  * quoted table names ('Sales ''2024''' with '' escape)
  * bracketed names ([Name] with ]] escape)
  * VAR / RETURN with variable scope (variables are never confused with tables)
  * measures and columns with the same name (resolved against the model catalog)

The analysis is purely structural: the expression is never evaluated.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set, Tuple

# --------------------------------------------------------------------------
# Tokens
# --------------------------------------------------------------------------

IDENT, QUOTED, BRACKET, STRING, NUMBER, OP, LPAREN, RPAREN, COMMA, LBRACE, RBRACE = (
    "IDENT", "QUOTED", "BRACKET", "STRING", "NUMBER", "OP", "LPAREN", "RPAREN", "COMMA", "LBRACE", "RBRACE",
)

_OPERATORS = ("&&", "||", "<=", ">=", "<>", "==", "=", "<", ">", "+", "-", "*", "/", "^", "&")

KEYWORDS = {"VAR", "RETURN", "IN", "NOT", "AND", "OR", "TRUE", "FALSE", "ASC", "DESC", "DEFINE", "EVALUATE", "MEASURE", "ORDER", "BY"}
_NON_CALL_KEYWORDS = {"VAR", "RETURN", "IN", "AND", "OR", "ASC", "DESC", "DEFINE", "EVALUATE", "MEASURE", "ORDER", "BY"}


@dataclass
class Token:
    kind: str
    text: str
    pos: int


def tokenize(expression: str) -> List[Token]:
    """Split a DAX expression into tokens, dropping whitespace and comments."""
    s = expression or ""
    n = len(s)
    i = 0
    tokens: List[Token] = []
    while i < n:
        c = s[i]
        if c.isspace():
            i += 1
            continue
        # comments
        if s.startswith("--", i) or s.startswith("//", i):
            j = s.find("\n", i)
            i = n if j < 0 else j + 1
            continue
        if s.startswith("/*", i):
            j = s.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        # delimited literals
        if c in "\"'[":
            close = {"\"": "\"", "'": "'", "[": "]"}[c]
            j = i + 1
            buf = []
            while j < n:
                if s[j] == close:
                    if j + 1 < n and s[j + 1] == close:  # escaped delimiter
                        buf.append(close)
                        j += 2
                        continue
                    break
                buf.append(s[j])
                j += 1
            kind = {"\"": STRING, "'": QUOTED, "[": BRACKET}[c]
            tokens.append(Token(kind, "".join(buf), i))
            i = j + 1
            continue
        if c.isdigit() or (c == "." and i + 1 < n and s[i + 1].isdigit()):
            j = i + 1
            while j < n and (s[j].isdigit() or s[j] == "."):
                j += 1
            if j < n and s[j] in "eE":
                k = j + 1
                if k < n and s[k] in "+-":
                    k += 1
                if k < n and s[k].isdigit():
                    j = k
                    while j < n and s[j].isdigit():
                        j += 1
            tokens.append(Token(NUMBER, s[i:j], i))
            i = j
            continue
        if c.isalpha() or c == "_":
            j = i + 1
            while j < n and (s[j].isalnum() or s[j] in "_."):
                j += 1
            tokens.append(Token(IDENT, s[i:j].rstrip("."), i))
            i = j
            continue
        single = {"(": LPAREN, ")": RPAREN, ",": COMMA, "{": LBRACE, "}": RBRACE}
        if c in single:
            tokens.append(Token(single[c], c, i))
            i += 1
            continue
        for op in _OPERATORS:
            if s.startswith(op, i):
                tokens.append(Token(OP, op, i))
                i += len(op)
                break
        else:
            i += 1  # unknown character (e.g. ';' separators) is skipped
    return tokens


# --------------------------------------------------------------------------
# AST
# --------------------------------------------------------------------------

@dataclass
class Node:
    """AST node.

    kind: call | group | braces | colref | bracket | ident | quoted | vardef |
          string | number | op | comma
    """
    kind: str
    value: str = ""
    table: str = ""
    args: List[List["Node"]] = field(default_factory=list)
    pos: int = 0


class _Parser:
    def __init__(self, tokens: List[Token]):
        self.t = tokens
        self.i = 0

    def peek(self, offset: int = 0) -> Optional[Token]:
        k = self.i + offset
        return self.t[k] if k < len(self.t) else None

    def seq(self, stops: Set[str]) -> List[Node]:
        out: List[Node] = []
        while self.i < len(self.t):
            tok = self.t[self.i]
            if tok.kind in stops:
                return out
            self.i += 1
            nxt = self.peek()
            if tok.kind == IDENT:
                up = tok.text.upper()
                if nxt is not None and nxt.kind == LPAREN and up not in _NON_CALL_KEYWORDS:
                    out.append(self._call(tok))
                elif up == "VAR" and nxt is not None and nxt.kind in (IDENT, QUOTED):
                    self.i += 1
                    out.append(Node("vardef", nxt.text, pos=nxt.pos))
                    if self.peek() is not None and self.peek().kind == OP and self.peek().text == "=":
                        self.i += 1
                elif nxt is not None and nxt.kind == BRACKET and up not in KEYWORDS:
                    self.i += 1
                    out.append(Node("colref", nxt.text, table=tok.text, pos=tok.pos))
                else:
                    out.append(Node("ident", tok.text, pos=tok.pos))
            elif tok.kind == QUOTED:
                if nxt is not None and nxt.kind == BRACKET:
                    self.i += 1
                    out.append(Node("colref", nxt.text, table=tok.text, pos=tok.pos))
                else:
                    out.append(Node("quoted", tok.text, pos=tok.pos))
            elif tok.kind == BRACKET:
                out.append(Node("bracket", tok.text, pos=tok.pos))
            elif tok.kind == STRING:
                out.append(Node("string", tok.text, pos=tok.pos))
            elif tok.kind == NUMBER:
                out.append(Node("number", tok.text, pos=tok.pos))
            elif tok.kind == OP:
                out.append(Node("op", tok.text, pos=tok.pos))
            elif tok.kind == COMMA:
                out.append(Node("comma", ",", pos=tok.pos))
            elif tok.kind == LPAREN:
                items = self.seq({RPAREN})
                self.i += 1
                out.append(Node("group", args=[items], pos=tok.pos))
            elif tok.kind == LBRACE:
                items = self.seq({RBRACE})
                self.i += 1
                out.append(Node("braces", args=[items], pos=tok.pos))
            # stray closing tokens are ignored
        return out

    def _call(self, tok: Token) -> Node:
        self.i += 1  # '('
        args: List[List[Node]] = []
        while True:
            arg = self.seq({COMMA, RPAREN})
            args.append(arg)
            cur = self.peek()
            if cur is None:
                break
            self.i += 1
            if cur.kind == RPAREN:
                break
        if len(args) == 1 and not args[0]:
            args = []
        return Node("call", tok.text.upper(), args=args, pos=tok.pos)


def parse(expression: str) -> List[Node]:
    return _Parser(tokenize(expression)).seq(set())


def iter_nodes(nodes: Iterable[Node]):
    for node in nodes:
        yield node
        for arg in node.args:
            yield from iter_nodes(arg)


# --------------------------------------------------------------------------
# Function catalog (structural categories)
# --------------------------------------------------------------------------

AGGREGATIONS = {"SUM", "AVERAGE", "MIN", "MAX", "COUNT", "COUNTA", "COUNTBLANK", "COUNTROWS",
                "DISTINCTCOUNT", "DISTINCTCOUNTNOBLANK", "MEDIAN", "PRODUCT", "APPROXIMATEDISTINCTCOUNT"}
ITERATORS = {"SUMX", "AVERAGEX", "COUNTX", "COUNTAX", "MINX", "MAXX", "PRODUCTX", "CONCATENATEX",
             "RANKX", "MEDIANX", "GEOMEANX", "PERCENTILEX.INC", "PERCENTILEX.EXC", "STDEVX.P",
             "STDEVX.S", "VARX.P", "VARX.S", "ADDCOLUMNS", "SELECTCOLUMNS", "GENERATE", "GENERATEALL",
             "MAXX", "TOPN"}
AGG_ITERATORS = {f for f in ITERATORS if f not in {"ADDCOLUMNS", "SELECTCOLUMNS", "GENERATE", "GENERATEALL", "TOPN"}}
FILTER_MODIFIERS = {"FILTER", "KEEPFILTERS", "REMOVEFILTERS", "ALL", "ALLEXCEPT", "ALLSELECTED",
                    "ALLNOBLANKROW", "ALLCROSSFILTERED", "CALCULATETABLE"}
FILTER_INSPECTION = {"SELECTEDVALUE", "HASONEVALUE", "HASONEFILTER", "ISFILTERED", "ISCROSSFILTERED",
                     "ISINSCOPE", "FILTERS", "ISSELECTEDMEASURE", "SELECTEDMEASURE"}
GROUPING = {"SUMMARIZE", "SUMMARIZECOLUMNS", "GROUPBY", "VALUES", "DISTINCT"}
RELATED_FUNCS = {"RELATED", "RELATEDTABLE", "LOOKUPVALUE"}
TIME_INTELLIGENCE = {"DATEADD", "DATESYTD", "DATESMTD", "DATESQTD", "SAMEPERIODLASTYEAR", "PARALLELPERIOD",
                     "DATESBETWEEN", "DATESINPERIOD", "TOTALYTD", "TOTALMTD", "TOTALQTD", "PREVIOUSMONTH",
                     "PREVIOUSYEAR", "PREVIOUSQUARTER", "NEXTMONTH", "NEXTYEAR", "STARTOFYEAR", "ENDOFYEAR",
                     "STARTOFMONTH", "ENDOFMONTH", "OPENINGBALANCEYEAR", "CLOSINGBALANCEYEAR"}
CONTEXT_TRANSITION = {"CALCULATE", "CALCULATETABLE"}

CONTEXT_LABELS = {
    "filter": "Filter argument (CALCULATE / FILTER / ALL / REMOVEFILTERS / KEEPFILTERS)",
    "iterator": "Iterator (SUMX, AVERAGEX, RANKX, ADDCOLUMNS...)",
    "userelationship": "USERELATIONSHIP",
    "crossfilter": "CROSSFILTER",
    "treatas": "TREATAS",
    "related": "RELATED / RELATEDTABLE / LOOKUPVALUE",
    "aggregation": "Simple aggregation (SUM, COUNTROWS, DISTINCTCOUNT...)",
    "grouping": "Grouping (VALUES, DISTINCT, SUMMARIZE...)",
    "filter_inspection": "Filter inspection (SELECTEDVALUE, ISFILTERED...)",
    "time_intelligence": "Time intelligence",
    "nameof": "NAMEOF (field parameter)",
    "value": "Scalar expression",
}


def _context_of(func: str, arg_index: int) -> Optional[str]:
    if func in CONTEXT_TRANSITION:
        return "filter" if arg_index >= 1 else None
    if func == "USERELATIONSHIP":
        return "userelationship"
    if func == "CROSSFILTER":
        return "crossfilter"
    if func == "TREATAS":
        return "treatas"
    if func in RELATED_FUNCS:
        return "related"
    if func == "NAMEOF":
        return "nameof"
    if func in FILTER_MODIFIERS:
        return "filter"
    if func in ITERATORS:
        return "iterator"
    if func in AGGREGATIONS:
        return "aggregation"
    if func in GROUPING:
        return "grouping"
    if func in FILTER_INSPECTION:
        return "filter_inspection"
    if func in TIME_INTELLIGENCE:
        return "time_intelligence"
    return None


# --------------------------------------------------------------------------
# Model catalog and reference resolution
# --------------------------------------------------------------------------

class DaxCatalog:
    """Model objects used to resolve names found in DAX (case-insensitive, as DAX is)."""

    def __init__(self):
        self.table_alias: Dict[str, str] = {}           # lower(name) -> canonical table
        self.columns: Dict[str, Dict[str, str]] = {}    # canonical table -> lower(col) -> col
        self.measures: Dict[str, Tuple[str, str]] = {}  # lower(name) -> (table, name)
        self.column_tables: Dict[str, Set[str]] = {}    # lower(col) -> {tables}

    def add_table(self, canonical: str, aliases: Iterable[str] = ()) -> None:
        self.columns.setdefault(canonical, {})
        for alias in [canonical, *aliases]:
            if alias:
                self.table_alias[alias.lower()] = canonical

    def add_column(self, table: str, column: str) -> None:
        self.columns.setdefault(table, {})[column.lower()] = column
        self.column_tables.setdefault(column.lower(), set()).add(table)

    def add_measure(self, table: str, name: str) -> None:
        self.measures[name.lower()] = (table, name)

    def table(self, name: str) -> Optional[str]:
        return self.table_alias.get((name or "").lower())

    @classmethod
    def from_tables(cls, tables: List[dict]) -> "DaxCatalog":
        cat = cls()
        for t in tables:
            name = t.get("name", "")
            cat.add_table(name, [t.get("declared_name", "")])
            for c in t.get("columns", []):
                cat.add_column(name, c.get("name", ""))
            for m in t.get("measures", []):
                cat.add_measure(name, m.get("name", ""))
        return cat


@dataclass
class Reference:
    kind: str              # column | measure | table | unresolved
    table: str
    name: str
    contexts: List[str]
    function: str = ""     # innermost enclosing function
    qualified: bool = False

    def key(self) -> Tuple[str, str, str]:
        return (self.kind, self.table, self.name)


@dataclass
class DaxAnalysis:
    references: List[Reference] = field(default_factory=list)
    functions: Dict[str, int] = field(default_factory=dict)
    operators: Dict[str, int] = field(default_factory=dict)
    variables: List[str] = field(default_factory=list)
    antipatterns: List[dict] = field(default_factory=list)
    fingerprint: str = ""
    shape_fingerprint: str = ""
    token_count: int = 0
    call_count: int = 0
    max_nesting: int = 0
    max_if_depth: int = 0
    has_error: bool = False

    # convenience views -------------------------------------------------
    def measure_refs(self) -> List[Reference]:
        return [r for r in self.references if r.kind == "measure"]

    def column_refs(self) -> List[Reference]:
        return [r for r in self.references if r.kind == "column"]

    def table_refs(self) -> List[Reference]:
        return [r for r in self.references if r.kind == "table"]

    def unresolved(self) -> List[Reference]:
        return [r for r in self.references if r.kind == "unresolved"]


def _single(arg: List[Node]) -> Optional[Node]:
    return arg[0] if len(arg) == 1 else None


def _is_table_node(node: Optional[Node], scopes: Set[str], catalog: Optional[DaxCatalog]) -> bool:
    if node is None or node.kind not in ("ident", "quoted"):
        return False
    if node.kind == "ident" and (node.value.lower() in scopes or node.value.upper() in KEYWORDS):
        return False
    return catalog is None or catalog.table(node.value) is not None


class DaxAnalyzer:
    """Analyze one DAX expression against a model catalog."""

    def __init__(self, catalog: Optional[DaxCatalog] = None):
        self.catalog = catalog or DaxCatalog()

    # ------------------------------------------------------------------
    def analyze(self, expression: str, home_table: str = "") -> DaxAnalysis:
        result = DaxAnalysis()
        tokens = tokenize(expression)
        result.token_count = len(tokens)
        try:
            ast = _Parser(tokens).seq(set())
        except Exception:  # defensive: malformed DAX never breaks the pipeline
            result.has_error = True
            return result

        self._extension_names = self._extension_columns(ast)
        self._expr_tables = set()
        for n in iter_nodes(ast):
            t = self.catalog.table(n.table if n.kind == "colref" else n.value) \
                if n.kind in ("ident", "quoted", "colref") else None
            if t:
                self._expr_tables.add(t)
        self._walk(ast, [], set(), home_table, result, 0)
        result.references = [r for r in result.references if r.kind != "extension"]

        result.variables = [n.value for n in iter_nodes(ast) if n.kind == "vardef"]
        result.call_count = sum(result.functions.values())
        result.max_if_depth = self._if_depth(ast)
        result.antipatterns = self._antipatterns(ast, result)
        result.fingerprint, result.shape_fingerprint = fingerprints(tokens)
        return result

    # ------------------------------------------------------------------
    @staticmethod
    def _extension_columns(ast: List[Node]) -> Set[str]:
        """Column names created inside the expression (ADDCOLUMNS, SELECTCOLUMNS, table constructors)."""
        names: Set[str] = {"value"} | {f"value{i}" for i in range(1, 11)}
        for node in iter_nodes(ast):
            if node.kind == "call" and node.value in {"ADDCOLUMNS", "SELECTCOLUMNS", "SUMMARIZE",
                                                     "SUMMARIZECOLUMNS", "GROUPBY", "ROW", "DATATABLE"}:
                for arg in node.args:
                    first = _single(arg)
                    if first is not None and first.kind == "string":
                        names.add(first.value.lower().strip("[]"))
        return names

    def _record(self, result: DaxAnalysis, ref: Reference, stack: List[Tuple[str, int]]) -> None:
        contexts: List[str] = []
        for func, idx in reversed(stack):
            ctx = _context_of(func, idx)
            if ctx and ctx not in contexts:
                contexts.append(ctx)
        ref.contexts = contexts or ["value"]
        ref.function = stack[-1][0] if stack else ""
        result.references.append(ref)

    def _resolve_bracket(self, name: str, home: str) -> Reference:
        cat = self.catalog
        low = name.lower()
        if low in cat.measures:
            t, n = cat.measures[low]
            return Reference("measure", t, n, [])
        home_c = cat.table(home) if home else None
        if home_c and low in cat.columns.get(home_c, {}):
            return Reference("column", home_c, cat.columns[home_c][low], [])
        if low in self._extension_names or low.startswith("@"):
            return Reference("extension", "", name, [])
        candidates = cat.column_tables.get(low, set())
        if len(candidates) == 1:
            t = next(iter(candidates))
            return Reference("column", t, cat.columns[t][low], [])
        scoped = candidates & self._expr_tables
        if len(scoped) == 1:
            t = next(iter(scoped))
            return Reference("column", t, cat.columns[t][low], [])
        return Reference("unresolved", "", name, [])

    def _resolve_qualified(self, table: str, name: str) -> Reference:
        cat = self.catalog
        t = cat.table(table)
        low = name.lower()
        if t and low in cat.columns.get(t, {}):
            return Reference("column", t, cat.columns[t][low], [], qualified=True)
        if low in cat.measures:
            mt, mn = cat.measures[low]
            return Reference("measure", mt, mn, [], qualified=True)
        if t is None or low in self._extension_names:
            # variable table or table created inside the expression
            return Reference("extension", table, name, [], qualified=True)
        return Reference("unresolved", t or table, name, [], qualified=True)

    def _walk(self, nodes: List[Node], stack, scopes: Set[str], home: str,
              result: DaxAnalysis, depth: int) -> None:
        result.max_nesting = max(result.max_nesting, depth)
        for node in nodes:
            k = node.kind
            if k == "vardef":
                scopes.add(node.value.lower())
            elif k == "op":
                result.operators[node.value] = result.operators.get(node.value, 0) + 1
            elif k == "call":
                result.functions[node.value] = result.functions.get(node.value, 0) + 1
                for i, arg in enumerate(node.args):
                    self._walk(arg, stack + [(node.value, i)], set(scopes), home, result, depth + 1)
            elif k in ("group", "braces"):
                for arg in node.args:
                    self._walk(arg, stack, set(scopes), home, result, depth)
            elif k == "colref":
                if node.table.lower() in scopes:
                    continue  # column of a table variable
                self._record(result, self._resolve_qualified(node.table, node.value), stack)
            elif k == "bracket":
                self._record(result, self._resolve_bracket(node.value, home), stack)
            elif k in ("ident", "quoted"):
                if k == "ident" and (node.value.lower() in scopes or node.value.upper() in KEYWORDS):
                    continue
                t = self.catalog.table(node.value)
                if t:
                    self._record(result, Reference("table", t, t, [], qualified=True), stack)

    # ------------------------------------------------------------------
    @staticmethod
    def _if_depth(nodes: List[Node], current: int = 0) -> int:
        best = current
        for node in nodes:
            inc = 1 if node.kind == "call" and node.value == "IF" else 0
            for arg in node.args:
                best = max(best, DaxAnalyzer._if_depth(arg, current + inc))
            best = max(best, current + inc)
        return best

    def _antipatterns(self, ast: List[Node], result: DaxAnalysis) -> List[dict]:
        found: Dict[str, dict] = {}

        def add(code: str, detail: str = "") -> None:
            spec = ANTIPATTERNS[code]
            entry = found.setdefault(code, {"code": code, "name": spec["name"], "severity": spec["severity"],
                                            "occurrences": 0, "fix": spec["fix"], "details": []})
            entry["occurrences"] += 1
            if detail and detail not in entry["details"] and len(entry["details"]) < 5:
                entry["details"].append(detail)

        def contains_iterator(nodes: List[Node]) -> bool:
            return any(n.kind == "call" and n.value in AGG_ITERATORS for n in iter_nodes(nodes))

        def visit(nodes: List[Node], scopes: Set[str]) -> None:
            for idx, node in enumerate(nodes):
                if node.kind == "vardef":
                    scopes.add(node.value.lower())
                if node.kind == "op" and node.value == "/":
                    nxt = nodes[idx + 1] if idx + 1 < len(nodes) else None
                    if nxt is None or nxt.kind != "number":
                        add("DAX005")
                if node.kind != "call":
                    for arg in node.args:
                        visit(arg, set(scopes))
                    continue
                f, args = node.value, node.args
                first = _single(args[0]) if args else None
                if f == "FILTER" and first is not None:
                    if _is_table_node(first, scopes, self.catalog):
                        add("DAX001", f"FILTER({first.value}, ...)")
                    elif first.kind == "call" and first.value == "ALL" and len(first.args) == 1 \
                            and _is_table_node(_single(first.args[0]), scopes, self.catalog):
                        add("DAX010", f"FILTER(ALL({_single(first.args[0]).value}), ...)")
                if f in AGG_ITERATORS and len(args) > 1 and any(contains_iterator(a) for a in args[1:]):
                    add("DAX002", f)
                if f in AGG_ITERATORS and first is not None and first.kind == "call" and first.value == "FILTER":
                    add("DAX007", f"{f}(FILTER(...))")
                if f in {"IFERROR", "ISERROR"}:
                    add("DAX006", f)
                if f == "COUNTROWS" and first is not None and first.kind == "call" \
                        and first.value in {"VALUES", "DISTINCT"} and len(first.args) == 1 \
                        and _single(first.args[0]) is not None and _single(first.args[0]).kind == "colref":
                    add("DAX008", f"COUNTROWS({first.value}(...))")
                if f in CONTEXT_TRANSITION and len(args) > 1:
                    cleared, predicated = set(), set()
                    for arg in args[1:]:
                        a = _single(arg)
                        if a is not None and a.kind == "call" and a.value in {"ALL", "REMOVEFILTERS"} \
                                and len(a.args) == 1 and _single(a.args[0]) is not None \
                                and _single(a.args[0]).kind == "colref":
                            c = _single(a.args[0])
                            cleared.add((c.table.lower(), c.value.lower()))
                        elif any(n.kind == "op" and n.value in {"=", "==", "<>", "<", ">", "<=", ">="} for n in arg):
                            for n in arg:
                                if n.kind == "colref":
                                    predicated.add((n.table.lower(), n.value.lower()))
                    for t, c in cleared & predicated:
                        add("DAX010", f"ALL/REMOVEFILTERS('{t}'[{c}]) + predicate on the same column")
                for arg in args:
                    visit(arg, set(scopes))

        visit(ast, set())
        if result.max_if_depth >= 3:
            add("DAX004", f"IF depth {result.max_if_depth}")
        if not result.variables and (result.call_count > 5 or result.token_count > 60):
            add("DAX003")
        return list(found.values())


# --------------------------------------------------------------------------
# Anti-pattern catalog (SQLBI / Tabular Editor BPA inspired)
# --------------------------------------------------------------------------

ANTIPATTERNS: Dict[str, dict] = {
    "DAX001": {"name": "FILTER over an entire table", "severity": "HIGH",
               "fix": "Filter the column instead: CALCULATE([M], T[Col] = x) or FILTER(VALUES(T[Col]), ...)"},
    "DAX002": {"name": "Nested iterators", "severity": "HIGH",
               "fix": "Pre-compute the inner iteration in a VAR or a separate measure"},
    "DAX003": {"name": "Complex expression without VAR", "severity": "MEDIUM",
               "fix": "Use VAR / RETURN to avoid repeated evaluation and improve readability"},
    "DAX004": {"name": "Deeply nested IF", "severity": "MEDIUM",
               "fix": "Replace nested IF with SWITCH(TRUE(), ...)"},
    "DAX005": {"name": "Division with '/' instead of DIVIDE", "severity": "LOW",
               "fix": "Use DIVIDE(numerator, denominator) to handle division by zero"},
    "DAX006": {"name": "IFERROR / ISERROR", "severity": "MEDIUM",
               "fix": "Prevent the error explicitly (DIVIDE, IF on the condition); IFERROR disables optimizations"},
    "DAX007": {"name": "Iterator over FILTER (SUMX(FILTER(...)))", "severity": "MEDIUM",
               "fix": "Use CALCULATE(SUM(...), <column predicate>) or KEEPFILTERS"},
    "DAX008": {"name": "COUNTROWS(VALUES(...)) instead of DISTINCTCOUNT", "severity": "LOW",
               "fix": "Use DISTINCTCOUNT(T[Col])"},
    "DAX009": {"name": "Measure without format string", "severity": "LOW",
               "fix": "Set formatString (or a dynamic format string) on the measure"},
    "DAX010": {"name": "Unnecessary ALL / REMOVEFILTERS", "severity": "MEDIUM",
               "fix": "A column predicate in CALCULATE already replaces the filter on that column; "
                      "FILTER(ALL(Table)) should filter columns instead"},
}

SEVERITY_ORDER = {"HIGH": 3, "MEDIUM": 2, "LOW": 1, "INFO": 0}


# --------------------------------------------------------------------------
# Fingerprints (duplicate detection by normalized token stream)
# --------------------------------------------------------------------------

def fingerprints(tokens: List[Token]) -> Tuple[str, str]:
    """Return (exact, shape) hashes of a normalized token stream.

    * exact: case-insensitive, whitespace/comments removed, variable names renamed.
    * shape: same, with string and number literals replaced by placeholders.
    """
    var_names: Dict[str, str] = {}
    for i, tok in enumerate(tokens):
        if tok.kind == IDENT and tok.text.upper() == "VAR" and i + 1 < len(tokens):
            var_names.setdefault(tokens[i + 1].text.lower(), f"v{len(var_names) + 1}")
    exact, shape = [], []
    for tok in tokens:
        if tok.kind in (IDENT, QUOTED) and tok.text.lower() in var_names:
            text = var_names[tok.text.lower()]
        elif tok.kind in (IDENT, OP):
            text = tok.text.upper()
        elif tok.kind in (QUOTED, BRACKET):
            text = f"{tok.kind}:{tok.text.lower()}"
        else:
            text = tok.text
        exact.append(text)
        shape.append({"STRING": "<s>", "NUMBER": "<n>"}.get(tok.kind, text))
    if not exact:
        return "", ""
    h = lambda parts: hashlib.sha1("\u241f".join(parts).encode("utf-8")).hexdigest()[:16]
    return h(exact), h(shape)


# --------------------------------------------------------------------------
# Lightweight helper without catalog
# --------------------------------------------------------------------------

def simple_column_refs(expression: str, default_table: str = "") -> List[Tuple[str, str]]:
    """(table, name) pairs for 'T'[X] / T[X] and bare [X] (assigned to default_table).

    Comment- and string-safe; does not distinguish measures from columns.
    """
    refs: List[Tuple[str, str]] = []
    for node in iter_nodes(parse(expression)):
        if node.kind == "colref":
            refs.append((node.table, node.value))
        elif node.kind == "bracket" and default_table:
            refs.append((default_table, node.value))
    return refs
