#!/usr/bin/env python3
"""
End-to-end data lineage of a semantic model and its report.

Builds one directed graph whose edges follow the data flow:

    source system -> source object -> Power Query query -> table -> column -> measure -> visual -> page

plus parameters (-> query), staging/text queries (-> query), calculated tables,
calculation items and bookmarks. Model-to-report links come from the reference
graph built by ``parse_references`` (DAX and report field references).

Each edge carries a ``confidence``:
- ``declared``: stated in TMDL/PBIR structure (partition of a table, column of a table,
  visual field, DAX reference resolved against the model).
- ``parsed``:   extracted from M or SQL text (connector arguments, FROM/JOIN of native SQL).
- ``inferred``: matched by column name only (source column -> model column).

Outputs:
- lineage.json
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import networkx as nx

from parsers.parse_power_query import source_system_key

NODE_TYPES = {
    "source_system": "Source system",
    "source_object": "Source object",
    "source_column": "Source column",
    "parameter": "Parameter",
    "query": "Power Query query",
    "table": "Table",
    "column": "Column",
    "measure": "Measure",
    "calculation_item": "Calculation item",
    "visual": "Visual",
    "page": "Page",
    "bookmark": "Bookmark",
    "report": "Report-level filter",
}
REPORT_TYPES = {"visual", "page", "bookmark", "report"}
STRUCTURAL_CONSUMERS = {"relationship", "sort_by_column", "group_by", "hierarchy_level", "rls_filter"}
CONFIDENCE_LABELS = {
    "declared": "Declared in the model/report files",
    "parsed": "Extracted from M or SQL text",
    "inferred": "Matched by column name only",
}
LIMITATIONS = [
    "Lineage stops at the objects named in this model (e.g. a Databricks table or view). Upstream pipelines "
    "(bronze/silver layers, views built on other tables) are not visible from the PBIP files.",
    "Other reports connected to this semantic model are not included; only the report in this PBIP is read.",
    "Source column -> model column links are matched by name (sourceColumn, renames in Power Query). "
    "Native SQL with SELECT * or column aliases is not parsed, so these links are marked 'inferred'.",
    "Dynamic M (sources built at refresh time from data) cannot be resolved from the text.",
]


def _db_objects(ds: Dict[str, Any]) -> List[Tuple[str, Dict[str, Any]]]:
    """(object name, attributes) of the physical objects read by a datasource entry."""
    a = ds.get("attributes", {}) or {}
    if ds.get("type") == "Databricks":
        tables = a.get("tables") or []
        if tables:
            return [(t, {"catalog": t.split(".")[0] if t.count(".") == 2 else a.get("catalog"),
                         "schema": t.split(".")[-2] if "." in t else None, "object": t.split(".")[-1]})
                    for t in tables]
        return [(a.get("catalog") or "(catalog)", {"catalog": a.get("catalog")})]
    if ds.get("type") == "Direct Lake Entity":
        name = ".".join(p for p in (a.get("schema"), a.get("entity")) if p)
        return [(name or "(entity)", {"schema": a.get("schema"), "object": a.get("entity")})]
    if ds.get("category") == "database":
        tables = a.get("tables") or []
        if tables:
            return [(t, {"database": a.get("database"), "schema": t.split(".")[-2] if "." in t else None,
                         "object": t.split(".")[-1]}) for t in tables]
        return [(a.get("database") or "(database)", {"database": a.get("database")})]
    if ds.get("category") in ("file", "web"):
        path = a.get("path") or ds.get("name")
        return [(a.get("file_name") or path, {"path": path, "file_type": a.get("file_type")})]
    if ds.get("category") == "power_query":
        return [(ds["name"], {"method": a.get("method"), "row_count": a.get("row_count")})]
    return []


def _system_label(ds: Dict[str, Any]) -> str:
    a = ds.get("attributes", {}) or {}
    if ds.get("type") == "Databricks":
        return f"Databricks {a.get('host') or '?'} {a.get('http_path') or ''}".strip()
    if ds.get("type") == "Direct Lake Entity":
        conn = a.get("connection") or {}
        return f"Direct Lake ({a.get('expression_source')}) {conn.get('server') or conn.get('host') or ''}".strip()
    if ds.get("category") == "database":
        return f"{ds.get('type')} {a.get('server') or '?'} / {a.get('database') or '?'}"
    if ds.get("category") in ("file", "web"):
        return f"{ds.get('type')} - {a.get('site') or a.get('location') or 'file'}"
    if ds.get("category") == "power_query":
        return "Data embedded in Power Query"
    return ds.get("type") or "Unknown"


class LineageBuilder:
    def __init__(self, datasources: Dict[str, Any], power_query: Dict[str, Any], storage: Dict[str, Any],
                 tables: List[dict], reference_graph: Optional[nx.DiGraph] = None):
        self.datasources = datasources or {}
        self.power_query = power_query or {}
        self.storage = storage or {}
        self.tables = [t for t in tables or [] if not t.get("is_auto_date")]
        self.ref_graph = reference_graph if reference_graph is not None else nx.DiGraph()
        self.g = nx.DiGraph()
        self.storage_by_table = {t["table"]: t for t in self.storage.get("tables", [])}

    # ------------------------------------------------------------------
    def _node(self, node: str, ntype: str, label: str, **attrs) -> str:
        if node not in self.g:
            self.g.add_node(node, type=ntype, label=label, **{k: v for k, v in attrs.items() if v not in (None, "", [])})
        return node

    def _edge(self, u: str, v: str, kind: str, confidence: str, **attrs) -> None:
        if u == v or self.g.has_edge(u, v):
            return
        self.g.add_edge(u, v, kind=kind, confidence=confidence, **{k: v_ for k, v_ in attrs.items() if v_})

    @staticmethod
    def _qnode(name: str) -> str:
        return f"query::{name}"

    # ------------------------------------------------------------------
    def build(self) -> Dict[str, Any]:
        self._sources_and_queries()
        self._tables_and_columns()
        self._model_and_report()
        return self._output()

    def _sources_and_queries(self) -> None:
        queries = self.power_query.get("queries", [])
        for p in self.power_query.get("parameters", []):
            self._node(f"parameter::{p['name']}", "parameter", p["name"], value=str(p.get("value")),
                       parameter_type=p.get("type"))
        for q in queries:
            self._node(self._qnode(q["id"]), "query", q["id"], role=q["role"], table=q.get("table"),
                       partition=q.get("partition"), mode=q.get("mode"), steps=q.get("step_count"),
                       source_file=q.get("source_file"), line=q.get("line"))
        names = {q["name"]: q["id"] for q in queries}
        for q in queries:
            target = self._qnode(q["id"])
            for p in q.get("parameters_used", []):
                if f"parameter::{p}" in self.g:
                    self._edge(f"parameter::{p}", target, "parameter", "parsed")
            for dep in q.get("references", []) + q.get("text_expressions_used", []):
                if dep in names:
                    self._edge(self._qnode(names[dep]), target, "query_reference", "parsed")

        self.query_objects: Dict[str, List[str]] = defaultdict(list)
        for ds in self.datasources.get("datasources", []):
            key = source_system_key(ds)
            if not key:
                continue
            qid = next((q["id"] for q in queries if q["name"] == ds["name"]
                        and q.get("partition") == ds.get("partition")), ds["name"])
            qnode = self._qnode(qid)
            if qnode not in self.g:
                continue
            system = self._node(f"system::{self._system_id(ds, key[1])}", "source_system", _system_label(ds),
                                source_type=ds["type"], category=ds["category"], **self._system_attrs(ds))
            for obj, attrs in _db_objects(ds):
                onode = self._node(f"source::{key[1]}::{obj}", "source_object", obj, source_type=ds["type"],
                                   category=ds["category"], **attrs)
                self._edge(system, onode, "contains", "parsed")
                self._edge(onode, qnode, "reads", "parsed",
                           via="native SQL" if ds.get("attributes", {}).get("native_query") else ds.get("connector"))
                self.query_objects[qid].append(onode)

    @staticmethod
    def _system_id(ds: Dict[str, Any], key: str) -> str:
        a = ds.get("attributes", {}) or {}
        if ds.get("category") in ("file", "web"):
            return f"{ds.get('type')}|{a.get('site') or a.get('location') or 'file'}"
        if ds.get("category") == "power_query":
            return "embedded"
        return key

    @staticmethod
    def _system_attrs(ds: Dict[str, Any]) -> Dict[str, Any]:
        a = ds.get("attributes", {}) or {}
        keys = ("host", "http_path", "warehouse_id", "server", "database", "site", "location")
        return {k: a.get(k) for k in keys}

    def _upstream_objects(self, qnode: str) -> List[str]:
        return sorted(n for n in nx.ancestors(self.g, qnode)
                      if self.g.nodes[n]["type"] == "source_object" and self.g.nodes[n].get("category") == "database")

    def _tables_and_columns(self) -> None:
        queries_by_table = defaultdict(list)
        for q in self.power_query.get("queries", []):
            if q.get("table"):
                queries_by_table[q["table"]].append(q)
        by_name = {q["name"]: q for q in self.power_query.get("queries", [])}

        for t in self.tables:
            st = self.storage_by_table.get(t["name"], {})
            tnode = self._node(f"table::{t['name']}", "table", t["name"], table_kind=t.get("table_kind"),
                               storage_mode=st.get("storage_mode"), is_hidden=t.get("is_hidden") or None)
            for q in queries_by_table.get(t["name"], []):
                self._edge(self._qnode(q["id"]), tnode, "loads", "declared",
                           partition=q.get("partition"), storage_mode=next(
                               (p["storage_mode"] for p in st.get("partitions", []) if p["name"] == q.get("partition")),
                               None))
            for p in st.get("partitions", []):
                if p.get("kind") == "entity" and p.get("expression_source"):
                    src = by_name.get(p["expression_source"])
                    if src:
                        self._edge(self._qnode(src["id"]), tnode, "loads", "declared", partition=p["name"],
                                   storage_mode=p["storage_mode"])

            table_queries = queries_by_table.get(t["name"], [])
            for c in t.get("columns", []):
                cnode = self._node(f"column::{t['name']}::{c['name']}", "column", f"{t['name']}[{c['name']}]",
                                   table=t["name"], column_kind=c.get("column_kind"),
                                   source_column=c.get("sourceColumn"))
                self._edge(tnode, cnode, "contains", "declared")
                if c.get("column_kind") == "DATA" and len(table_queries) == 1:
                    self._source_columns(table_queries[0], c, cnode, by_name)

    def _source_columns(self, q: dict, c: dict, cnode: str, by_name: Dict[str, dict]) -> None:
        name = c.get("sourceColumn") or c["name"]
        origin = (q.get("column_origins") or {}).get(name) or {"kind": "source", "from": [name]}
        if origin["kind"] == "expanded" and origin.get("query") in by_name:
            objects = self._upstream_objects(self._qnode(by_name[origin["query"]]["id"]))
        elif origin["kind"] == "constant":
            return
        else:
            objects = self._upstream_objects(self._qnode(q["id"]))
        if len(objects) != 1:
            return
        for col in origin.get("from", []):
            snode = self._node(f"source_column::{objects[0]}::{col}", "source_column",
                               f"{self.g.nodes[objects[0]]['label']}.{col}", source_object=objects[0])
            self._edge(objects[0], snode, "contains", "inferred")
            self._edge(snode, cnode, "feeds", "inferred", transform=origin["kind"] if origin["kind"] != "source" else None)

    def _model_and_report(self) -> None:
        type_map = {"calculated_table": "table", "field_parameter": "table"}
        keep = {"measure", "column", "calculated_table", "field_parameter", "calculation_item",
                "visual", "page", "bookmark", "report"}
        for node, data in self.ref_graph.nodes(data=True):
            ntype = data.get("type")
            if ntype not in keep:
                continue
            ntype = type_map.get(ntype, ntype)
            if node in self.g:
                continue
            if ntype == "measure":
                label = f"[{data.get('name')}]"
            elif ntype in ("visual", "bookmark", "page"):
                label = data.get("name") or node.split("::")[-1]
            else:
                label = data.get("name") or node
            self._node(node, ntype, label, table=data.get("table"), page_id=data.get("page_id"),
                       page_name=data.get("page_name"))
        for consumer, obj, data in self.ref_graph.edges(data=True):
            if data.get("consumer_type") in STRUCTURAL_CONSUMERS:
                continue
            if consumer in self.g and obj in self.g:
                self._edge(obj, consumer, data.get("consumer_type") or "reference", "declared")
        for node, data in list(self.g.nodes(data=True)):
            if data["type"] == "visual" and data.get("page_id"):
                page = self._node(f"page::{data['page_id']}", "page", data.get("page_name") or data["page_id"],
                                  page_id=data["page_id"], page_name=data.get("page_name"))
                self._edge(node, page, "on_page", "declared")

    # ------------------------------------------------------------------
    def _impact(self, node: str) -> Dict[str, Any]:
        down = nx.descendants(self.g, node)
        types = Counter(self.g.nodes[n]["type"] for n in down)
        pages = sorted({self.g.nodes[n].get("page_name") or self.g.nodes[n]["label"]
                        for n in down if self.g.nodes[n]["type"] == "page"})
        return {
            "tables": sorted(self.g.nodes[n]["label"] for n in down if self.g.nodes[n]["type"] == "table"),
            "columns": types.get("column", 0),
            "measures": types.get("measure", 0),
            "visuals": types.get("visual", 0),
            "pages": pages,
            "bookmarks": types.get("bookmark", 0),
            "used_in_report": any(self.g.nodes[n]["type"] in REPORT_TYPES for n in down),
        }

    def _output(self) -> Dict[str, Any]:
        g = self.g
        sources = []
        for n, d in g.nodes(data=True):
            if d["type"] != "source_object":
                continue
            system = next((p for p in g.predecessors(n) if g.nodes[p]["type"] == "source_system"), None)
            queries = sorted(g.nodes[s]["label"] for s in g.successors(n) if g.nodes[s]["type"] == "query")
            sources.append({"id": n, "object": d["label"], "system": g.nodes[system]["label"] if system else "",
                            "source_type": d.get("source_type"), "category": d.get("category"),
                            **{k: d.get(k) for k in ("catalog", "schema", "database", "path")},
                            "queries": queries, **self._impact(n)})
        sources.sort(key=lambda s: (s["category"] or "", s["system"], s["object"]))

        table_rows = []
        for t in self.tables:
            node = f"table::{t['name']}"
            if node not in g:
                continue
            up = nx.ancestors(g, node)
            table_rows.append({
                "table": t["name"],
                "table_kind": t.get("table_kind"),
                "storage_mode": g.nodes[node].get("storage_mode"),
                "source_objects": sorted(g.nodes[n]["label"] for n in up if g.nodes[n]["type"] == "source_object"),
                "source_systems": sorted(g.nodes[n]["label"] for n in up if g.nodes[n]["type"] == "source_system"),
                "queries": sorted(g.nodes[n]["label"] for n in up if g.nodes[n]["type"] == "query"),
                "parameters": sorted(g.nodes[n]["label"] for n in up if g.nodes[n]["type"] == "parameter"),
                "upstream_tables": sorted(g.nodes[n]["label"] for n in up if g.nodes[n]["type"] == "table"),
                **self._impact(node),
            })

        no_source = [r["table"] for r in table_rows
                     if not r["source_objects"] and not r["upstream_tables"]
                     and r["table_kind"] not in ("CALCULATION_GROUP",)]
        mapped_cols = sum(1 for n, d in g.nodes(data=True) if d["type"] == "column"
                          and any(g.nodes[p]["type"] == "source_column" for p in g.predecessors(n)))
        data_cols = sum(1 for n, d in g.nodes(data=True) if d["type"] == "column" and d.get("column_kind") == "DATA")
        return {
            "analysis_type": "structural",
            "direction": "Edges follow the data flow: upstream -> downstream.",
            "node_types": NODE_TYPES,
            "confidence_labels": CONFIDENCE_LABELS,
            "nodes": [{"id": n, **d} for n, d in g.nodes(data=True)],
            "edges": [{"source": u, "target": v, **d} for u, v, d in g.edges(data=True)],
            "sources": sources,
            "tables": table_rows,
            "summary": {
                "nodes": g.number_of_nodes(),
                "edges": g.number_of_edges(),
                "nodes_by_type": dict(Counter(d["type"] for _, d in g.nodes(data=True))),
                "edges_by_kind": dict(Counter(d["kind"] for _, _, d in g.edges(data=True))),
                "edges_by_confidence": dict(Counter(d["confidence"] for _, _, d in g.edges(data=True))),
                "source_systems": sum(1 for _, d in g.nodes(data=True) if d["type"] == "source_system"),
                "source_objects": len(sources),
                "source_objects_used_in_report": sum(1 for s in sources if s["used_in_report"]),
                "source_objects_not_used_in_report": [s["object"] for s in sources if not s["used_in_report"]],
                "tables_with_source": sum(1 for r in table_rows if r["source_objects"]),
                "tables_without_source": no_source,
                "data_columns": data_cols,
                "data_columns_with_source_column": mapped_cols,
            },
            "limitations": LIMITATIONS,
        }


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Helpers for consumers of lineage.json (app, docs)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def lineage_graph(lineage: Dict[str, Any]) -> nx.DiGraph:
    g = nx.DiGraph()
    for n in lineage.get("nodes", []):
        g.add_node(n["id"], **{k: v for k, v in n.items() if k != "id"})
    for e in lineage.get("edges", []):
        g.add_edge(e["source"], e["target"], **{k: v for k, v in e.items() if k not in ("source", "target")})
    return g


def trace(g: nx.DiGraph, node: str, direction: str = "both",
          types: Optional[Iterable[str]] = None) -> nx.DiGraph:
    """Subgraph with ``node`` and everything upstream and/or downstream of it, optionally limited to node types."""
    keep: Set[str] = {node}
    if direction in ("up", "both"):
        keep |= nx.ancestors(g, node)
    if direction in ("down", "both"):
        keep |= nx.descendants(g, node)
    if types is not None:
        allowed = set(types)
        keep = {n for n in keep if n == node or g.nodes[n].get("type") in allowed}
        sub = nx.DiGraph()
        sub.add_nodes_from((n, g.nodes[n]) for n in keep)
        for u in keep:
            # walk until the first kept node on every branch (skipped node types are collapsed)
            stack, seen = list(g.successors(u)), set()
            while stack:
                v = stack.pop()
                if v in seen:
                    continue
                seen.add(v)
                if v in keep:
                    sub.add_edge(u, v)
                elif v in g:
                    stack.extend(g.successors(v))
        return sub
    return g.subgraph(keep).copy()


def parse_lineage(datasources: Dict[str, Any], power_query: Dict[str, Any], storage: Dict[str, Any],
                  tables: List[dict], reference_graph: Optional[nx.DiGraph] = None,
                  output_file: Optional[str] = None) -> Dict[str, Any]:
    result = LineageBuilder(datasources, power_query, storage, tables, reference_graph).build()
    if output_file:
        out = Path(output_file)
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False, default=str)
    return result
