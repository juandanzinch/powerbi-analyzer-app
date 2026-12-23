#!/usr/bin/env python3
"""
Generic, indentation-based TMDL reader.

Turns a TMDL document into a tree of ``TmdlNode`` objects without knowing the
semantics of each keyword. Supported line forms:

    /// description                   -> description of the next object
    keyword name [= expression]       -> object (children at deeper indentation)
    keyword                           -> object when it has children, flag otherwise
    key: value                        -> scalar property
    key = expression                  -> expression property (multi-line allowed)

Multi-line expressions of objects are indented two levels deeper than the object
(one level deeper than its properties), as defined by the TMDL specification.
Fenced ``` blocks are read verbatim.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple, Union

_KEYWORD = re.compile(r"^(?P<kw>[A-Za-z_][\w]*)(?P<rest>.*)$")

PropertyValue = Union[str, bool]


@dataclass
class TmdlNode:
    kind: str
    name: str = ""
    expression: str = ""
    properties: Dict[str, PropertyValue] = field(default_factory=dict)
    children: List["TmdlNode"] = field(default_factory=list)
    description: str = ""
    line: int = 0

    def prop(self, key: str, default: Optional[str] = None) -> Optional[str]:
        value = self.properties.get(key)
        return value if isinstance(value, str) else default

    def flag(self, key: str) -> bool:
        """True for bare flags (``isHidden``) and ``key: true`` properties."""
        value = self.properties.get(key)
        if isinstance(value, bool):
            return value
        return isinstance(value, str) and value.strip().lower() == "true"

    def find(self, kind: str) -> List["TmdlNode"]:
        return [c for c in self.children if c.kind == kind]

    def first(self, kind: str) -> Optional["TmdlNode"]:
        return next((c for c in self.children if c.kind == kind), None)

    def walk(self) -> Iterator["TmdlNode"]:
        for child in self.children:
            yield child
            yield from child.walk()

    def annotations(self) -> Dict[str, str]:
        return {a.name: a.expression for a in self.find("annotation")}


def unquote_name(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        return text[1:-1].replace("''", "'")
    return text


def _unquote_value(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] == "'":
        return text[1:-1].replace("''", "'")
    if len(text) >= 2 and text[0] == text[-1] == '"' and '"' not in text[1:-1]:
        return text[1:-1]
    return text


def _level(line: str) -> int:
    tabs = len(line) - len(line.lstrip("\t"))
    spaces = len(line[tabs:]) - len(line[tabs:].lstrip(" "))
    return tabs + spaces // 4


def _split_name(rest: str) -> Tuple[str, Optional[str]]:
    """Split ``'Name' = expr`` / ``Name = expr`` / ``Name`` into (name, expr|None)."""
    rest = rest.strip()
    if rest.startswith("'"):
        i = 1
        while i < len(rest):
            if rest[i] == "'":
                if i + 1 < len(rest) and rest[i + 1] == "'":
                    i += 2
                    continue
                break
            i += 1
        name, tail = rest[: i + 1], rest[i + 1:].strip()
        if tail.startswith("="):
            return unquote_name(name), tail[1:].strip()
        return unquote_name(name), None
    if "=" in rest:
        name, expr = rest.split("=", 1)
        return name.strip(), expr.strip()
    return rest, None


class _Reader:
    def __init__(self, text: str):
        self.lines = text.splitlines()
        self.n = len(self.lines)

    def _next_content(self, i: int) -> int:
        while i < self.n and not self.lines[i].strip():
            i += 1
        return i

    def _read_expression(self, inline: str, i: int, min_level: int) -> Tuple[str, int]:
        """Read an expression starting with ``inline`` and continuing on lines >= min_level."""
        if inline.startswith("```"):
            body = [inline[3:]]
            if inline.count("```") >= 2:
                return inline.strip("`").strip(), i
            while i < self.n:
                line = self.lines[i]
                i += 1
                if "```" in line:
                    body.append(line.split("```", 1)[0])
                    break
                body.append(line)
            return _dedent(body), i

        body = [inline] if inline else []
        while i < self.n:
            line = self.lines[i]
            if line.strip() and _level(line) < min_level:
                break
            body.append(line)
            i += 1
        return _dedent(body), i

    def read_block(self, i: int, level: int) -> Tuple[List[TmdlNode], Dict[str, PropertyValue], int]:
        """Read sibling lines at ``level`` into (objects, properties, next_index)."""
        children: List[TmdlNode] = []
        props: Dict[str, PropertyValue] = {}
        description: List[str] = []

        while True:
            i = self._next_content(i)
            if i >= self.n:
                break
            line = self.lines[i]
            lvl = _level(line)
            if lvl < level:
                break
            stripped = line.strip()
            if lvl > level:
                i += 1  # orphan line (unexpected indentation) - ignore
                continue

            if stripped.startswith("///"):
                description.append(stripped[3:].strip())
                i += 1
                continue

            match = _KEYWORD.match(stripped)
            if not match:
                i += 1
                continue
            kw, rest = match.group("kw"), match.group("rest")
            line_no = i + 1
            i += 1

            if rest.startswith(":"):
                props[kw] = _unquote_value(rest[1:])
                description.clear()
                continue

            if rest.strip().startswith("="):
                props[kw], i = self._read_expression(rest.strip()[1:].strip(), i, level + 1)
                description.clear()
                continue

            name, expr = _split_name(rest)
            if not rest.strip():
                nxt = self._next_content(i)
                if nxt >= self.n or _level(self.lines[nxt]) <= level:
                    props[kw] = True
                    description.clear()
                    continue

            node = TmdlNode(kind=kw, name=name, line=line_no, description="\n".join(description))
            description = []
            if expr is not None:
                node.expression, i = self._read_expression(expr, i, level + 2)
            node.children, node.properties, i = self.read_block(i, level + 1)
            children.append(node)

        return children, props, i


def _dedent(lines: List[str]) -> str:
    while lines and not lines[-1].strip():
        lines.pop()
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines:
        return ""
    first, rest = lines[0], lines[1:]
    indents = [len(l.expandtabs(4)) - len(l.expandtabs(4).lstrip()) for l in rest if l.strip()]
    cut = min(indents) if indents else 0
    return "\n".join([first.strip()] + [l.expandtabs(4)[cut:].rstrip() for l in rest]).strip()


def parse_tmdl(text: str) -> TmdlNode:
    """Parse TMDL text into a synthetic root node (kind ``document``)."""
    reader = _Reader(text)
    children, props, _ = reader.read_block(0, 0)
    return TmdlNode(kind="document", children=children, properties=props)


def read_tmdl_text(path: Path) -> str:
    """Read a TMDL file, tolerating a UTF-8 BOM and undecodable bytes."""
    try:
        return Path(path).read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        return Path(path).read_text(encoding="utf-8", errors="ignore")


def read_tmdl_file(path: Path) -> TmdlNode:
    return parse_tmdl(read_tmdl_text(path))


def relative_path(file_path: Path, root: Path) -> str:
    """Path of ``file_path`` relative to ``root``, or its absolute form when outside it."""
    try:
        return str(Path(file_path).relative_to(root))
    except ValueError:
        return str(file_path)
