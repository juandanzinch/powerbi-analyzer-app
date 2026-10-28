"""
Extract field references (columns, measures, hierarchy levels) consumed by the
report layer of a PBIR project.

Structural analysis only: reads report.json, pages/*/page.json,
pages/*/visuals/*/visual.json, pages/*/visuals/*/mobile.json and
bookmarks/*.bookmark.json. Nothing is rendered or executed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

SLICER_TYPES = {"slicer", "advancedSlicerVisual", "listSlicer", "textSlicer", "buttonSlicer"}

CONSUMER_LABELS = {
    "visual_field": "Visual field (values, axis, legend, rows...)",
    "slicer": "Slicer field",
    "visual_sort": "Visual sort",
    "visual_filter": "Visual-level filter",
    "conditional_formatting": "Conditional / data-bound formatting",
    "format_selector": "Format selector (not a data usage)",
    "page_filter": "Page-level filter",
    "drillthrough_filter": "Drillthrough field",
    "tooltip_filter": "Tooltip page field",
    "report_filter": "Report-level filter",
    "bookmark": "Bookmark state",
    "mobile_layout": "Mobile layout",
    "visual_state": "Visual expansion state (matrix drill level)",
    "visual_other": "Other visual property",
}

# consumer types that are not an actual data usage
NON_USAGE_CONSUMERS = {"format_selector"}

FieldRef = Tuple[str, str, str, str]  # (object_type, entity, name, extra)


def _load(path: Path) -> Optional[dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _source_entity(expr: Any, aliases: Dict[str, str]) -> str:
    if not isinstance(expr, dict):
        return ""
    src = expr.get("SourceRef")
    if isinstance(src, dict):
        return src.get("Entity") or aliases.get(src.get("Source", ""), "")
    return ""


def resolve_field(obj: dict, aliases: Dict[str, str]) -> Optional[FieldRef]:
    """Resolve a PBIR field expression to (object_type, entity, name, hierarchy_info)."""
    if "Column" in obj and isinstance(obj["Column"], dict):
        c = obj["Column"]
        return ("column", _source_entity(c.get("Expression"), aliases), c.get("Property", ""), "")
    if "Measure" in obj and isinstance(obj["Measure"], dict):
        m = obj["Measure"]
        return ("measure", _source_entity(m.get("Expression"), aliases), m.get("Property", ""), "")
    if "Aggregation" in obj and isinstance(obj["Aggregation"], dict):
        inner = obj["Aggregation"].get("Expression")
        return resolve_field(inner, aliases) if isinstance(inner, dict) else None
    if "HierarchyLevel" in obj and isinstance(obj["HierarchyLevel"], dict):
        hl = obj["HierarchyLevel"]
        level = hl.get("Level", "")
        h = (hl.get("Expression") or {}).get("Hierarchy") or {}
        hexpr = h.get("Expression") or {}
        variation = hexpr.get("PropertyVariationSource")
        if isinstance(variation, dict):
            # auto date/time hierarchy of a date column -> the date column itself
            entity = _source_entity(variation.get("Expression"), aliases)
            return ("column", entity, variation.get("Property", ""), f"auto-date {level}")
        return ("hierarchy_level", _source_entity(hexpr, aliases), h.get("Hierarchy", ""), level)
    return None


def _walk_fields(obj: Any, path: List[str], aliases: Dict[str, str]):
    """Yield (FieldRef, path) for every field reference under obj."""
    if isinstance(obj, dict):
        frm = obj.get("From")
        if isinstance(frm, list):
            aliases = dict(aliases)
            for item in frm:
                if isinstance(item, dict) and item.get("Name") and item.get("Entity"):
                    aliases[item["Name"]] = item["Entity"]
        ref = resolve_field(obj, aliases)
        if ref is not None and ref[2]:
            yield ref, path
            return
        for k, v in obj.items():
            yield from _walk_fields(v, path + [k], aliases)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_fields(v, path, aliases)


def _visual_consumer(path: List[str], visual_type: str) -> Tuple[str, str]:
    if "queryState" in path:
        idx = path.index("queryState")
        role = path[idx + 1] if idx + 1 < len(path) else ""
        return ("slicer" if visual_type in SLICER_TYPES else "visual_field"), role
    if "sortDefinition" in path:
        return "visual_sort", ""
    if "filterConfig" in path:
        return "visual_filter", ""
    if "selector" in path:
        return "format_selector", ""
    if "objects" in path and ("filter" in path or "selfFilter" in path):
        return "visual_filter", "saved selection"
    if "objects" in path or "visualContainerObjects" in path:
        key = "objects" if "objects" in path else "visualContainerObjects"
        idx = path.index(key)
        obj = path[idx + 1] if idx + 1 < len(path) else ""
        prop = path[idx + 3] if idx + 3 < len(path) and path[idx + 2] == "properties" else ""
        return "conditional_formatting", f"{obj}.{prop}".strip(".")
    if "expansionStates" in path:
        return "visual_state", "expansion state"
    return "visual_other", ""


class ReportReferenceExtractor:
    def __init__(self, report_dir: Path,
                 resolve_table: Callable[[str], str] = lambda t: t,
                 hierarchy_column: Callable[[str, str, str], Optional[str]] = lambda t, h, l: None):
        self.report_dir = Path(report_dir)
        self.resolve_table = resolve_table
        self.hierarchy_column = hierarchy_column
        self.consumers: List[dict] = []
        self.visuals: Dict[str, dict] = {}
        self.pages: Dict[str, dict] = {}
        self.bookmarks: List[dict] = []
        self.files_read = {"report": 0, "pages": 0, "visuals": 0, "mobile": 0, "bookmarks": 0}
        self._seen = set()

    # ------------------------------------------------------------------
    def _emit(self, ref: FieldRef, consumer_type: str, **ctx) -> None:
        obj_type, entity, name, extra = ref
        table = self.resolve_table(entity) or entity
        hierarchy = ""
        if obj_type == "hierarchy_level":
            hierarchy = f"{name}.{extra}"
            col = self.hierarchy_column(table, name, extra)
            if col:
                obj_type, name = "column", col
        rec = {
            "object_type": obj_type, "table": table, "name": name, "consumer_type": consumer_type,
            "page_id": ctx.get("page_id", ""), "page_name": ctx.get("page_name", ""),
            "page_type": ctx.get("page_type", ""), "page_hidden": ctx.get("page_hidden", False),
            "visual_id": ctx.get("visual_id", ""), "visual_type": ctx.get("visual_type", ""),
            "visual_title": ctx.get("visual_title", ""), "role": ctx.get("role", ""),
            "bookmark": ctx.get("bookmark", ""), "hierarchy": hierarchy or (extra if extra.startswith("auto-date") else ""),
        }
        key = tuple(rec[k] for k in ("object_type", "table", "name", "consumer_type", "page_id",
                                     "visual_id", "role", "bookmark"))
        if key in self._seen:
            return
        self._seen.add(key)
        self.consumers.append(rec)

    # ------------------------------------------------------------------
    def extract(self) -> Dict[str, Any]:
        if not self.report_dir.exists():
            return self.result()
        report = _load(self.report_dir / "report.json")
        if report:
            self.files_read["report"] += 1
            for ref, _ in _walk_fields(report.get("filterConfig", {}), ["filterConfig"], {}):
                self._emit(ref, "report_filter")

        pages_dir = self.report_dir / "pages"
        if pages_dir.exists():
            for page_dir in sorted(p for p in pages_dir.iterdir() if p.is_dir()):
                self._page(page_dir)

        bm_dir = self.report_dir / "bookmarks"
        if bm_dir.exists():
            for f in sorted(bm_dir.glob("*.bookmark.json")):
                self._bookmark(f)
        return self.result()

    def _page(self, page_dir: Path) -> None:
        page = _load(page_dir / "page.json") or {}
        if page:
            self.files_read["pages"] += 1
        page_id = page.get("name", page_dir.name)
        binding = page.get("pageBinding") or {}
        page_type = "Tooltip" if page.get("type") == "Tooltip" else (
            "Drillthrough" if binding.get("type") == "Drillthrough" else "Standard")
        info = {"page_id": page_id, "page_name": page.get("displayName", page_id), "page_type": page_type,
                "page_hidden": page.get("visibility") == "HiddenInViewMode"}
        self.pages[page_id] = dict(info, visuals=0)
        filter_consumer = {"Drillthrough": "drillthrough_filter", "Tooltip": "tooltip_filter"}.get(page_type, "page_filter")
        for ref, _ in _walk_fields(page.get("filterConfig", {}), ["filterConfig"], {}):
            self._emit(ref, filter_consumer, **info)
        for ref, _ in _walk_fields(binding.get("parameters", []), ["pageBinding"], {}):
            self._emit(ref, "drillthrough_filter", **info)

        visuals_dir = page_dir / "visuals"
        if not visuals_dir.exists():
            return
        for vdir in sorted(p for p in visuals_dir.iterdir() if p.is_dir()):
            data = _load(vdir / "visual.json")
            if data is None:
                continue
            self.files_read["visuals"] += 1
            visual = data.get("visual") or {}
            vtype = visual.get("visualType", "visualGroup" if "visualGroup" in data else "")
            vid = data.get("name", vdir.name)
            title = self._title(visual)
            vctx = dict(info, visual_id=vid, visual_type=vtype, visual_title=title)
            self.visuals[f"{page_id}/{vid}"] = {**vctx, "fields": 0}
            self.pages[page_id]["visuals"] += 1
            for ref, path in _walk_fields(data, [], {}):
                consumer, role = _visual_consumer(path, vtype)
                self._emit(ref, consumer, role=role, **vctx)
                self.visuals[f"{page_id}/{vid}"]["fields"] += 1
            mobile = _load(vdir / "mobile.json")
            if mobile is not None:
                self.files_read["mobile"] += 1
                for ref, _ in _walk_fields(mobile, [], {}):
                    self._emit(ref, "mobile_layout", **vctx)

    @staticmethod
    def _title(visual: dict) -> str:
        try:
            for key in ("visualContainerObjects", "objects"):
                title = (visual.get(key) or {}).get("title") or []
                for entry in title:
                    lit = entry["properties"]["text"]["expr"]["Literal"]["Value"]
                    return str(lit).strip("'")
        except (KeyError, TypeError):
            pass
        return ""

    def _bookmark(self, f: Path) -> None:
        data = _load(f)
        if not data:
            return
        self.files_read["bookmarks"] += 1
        name = data.get("displayName", f.stem)
        state = data.get("explorationState") or {}
        page_id = state.get("activeSection", "")
        page = self.pages.get(page_id, {})
        self.bookmarks.append({"name": name, "page_id": page_id, "page_name": page.get("page_name", page_id)})
        for ref, _ in _walk_fields(state, [], {}):
            self._emit(ref, "bookmark", bookmark=name, page_id=page_id, page_name=page.get("page_name", page_id))

    # ------------------------------------------------------------------
    def result(self) -> Dict[str, Any]:
        by_type: Dict[str, int] = {}
        for c in self.consumers:
            by_type[c["consumer_type"]] = by_type.get(c["consumer_type"], 0) + 1
        return {
            "consumers": self.consumers,
            "visuals": self.visuals,
            "pages": self.pages,
            "bookmarks": self.bookmarks,
            "files_read": self.files_read,
            "consumers_by_type": by_type,
        }


def iter_usage(consumers: Iterable[dict]):
    """Consumers that represent actual data usage (excludes format selectors)."""
    return (c for c in consumers if c["consumer_type"] not in NON_USAGE_CONSUMERS)
