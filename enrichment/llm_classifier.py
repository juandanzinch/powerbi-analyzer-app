#!/usr/bin/env python3
"""
Foundation Model enrichment for table classification.

Enhances heuristic classifications using a Databricks Foundation Model
endpoint.  Only reclassifies tables whose heuristic confidence falls
below a configurable threshold.  Falls back gracefully to the heuristic
result on any failure — the pipeline never depends on the LLM.

Switch logic (evaluated once per pipeline run):
    FM_ENDPOINT_NAME env-var set and reachable  →  AI classification
    FM_ENDPOINT_NAME empty / unset / unreachable →  heuristic only

Model routing (comma-separated endpoints in FM_ENDPOINT_NAME):
    Single endpoint   →  used for all batches
    Two endpoints      →  first = precision (≤ ROUTING_THRESHOLD tables)
                           second = throughput (> ROUTING_THRESHOLD tables)
    Fallback           →  if selected model fails, try the other before
                           giving up to heuristic

Every table in the output carries ``classification_method``:
    "ai"        – classified (or confirmed) by the Foundation Model
    "heuristic" – classified by the deterministic rule engine
"""

from __future__ import annotations

import json
import logging
import os
from collections import Counter
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ── configurable defaults ────────────────────────────────────────────────
DEFAULT_CONFIDENCE_THRESHOLD = 0.80
ROUTING_THRESHOLD = 5  # tables ≤ this → precision model, > this → throughput
VALID_CLASSIFICATIONS = frozenset(
    {"FACT", "DIMENSION", "BRIDGE", "CALCULATION", "PARAMETER"}
)

# ── system prompt ────────────────────────────────────────────────────────
SYSTEM_PROMPT = (
    "You are a Power BI semantic-model expert.  Classify each table into "
    "exactly ONE of these categories based on its structural metadata.\n"
    "\n"
    "Categories:\n"
    "- FACT: Transactional / event table.  Many numeric columns suited for "
    "aggregation, multiple outgoing many-to-one relationships to dimensions, "
    "few incoming relationships.  Typical names: sales, orders, transactions, "
    "spend, ledger, events, entries.\n"
    "- DIMENSION: Lookup / reference table.  Descriptive text attributes, "
    "incoming relationships from fact tables, a unique key column.  Typical "
    "names: customer, product, date, calendar, region, category, employee.\n"
    "- BRIDGE: Mapping table resolving a many-to-many.  Very few columns "
    "(2-4, mostly keys), connects two other tables.  Typical names: bridge, "
    "map, mapping, xref, link.\n"
    "- CALCULATION: Measure-only table.  Contains primarily DAX measures "
    "with very few or no data columns, usually isolated.  Typical names: "
    "measures, calculations, KPIs, metrics.\n"
    "- PARAMETER: What-if or field-parameter table.  Very few columns "
    "(1-3), often created with DATATABLE(), typically isolated.  Typical "
    "names: parameter, selector, slicer.\n"
    "\n"
    "For each table return a JSON object:\n"
    '{"table_name": "exact name", "classification": "CATEGORY", '
    '"confidence": 0.50-0.98, "reasoning": "one concise sentence"}\n'
    "\n"
    "Return ONLY a JSON array of objects.  No markdown fences, no "
    "explanation outside the array."
)


# ════════════════════════════════════════════════════════════════════════
# Public entry point
# ════════════════════════════════════════════════════════════════════════

def enrich_classifications(
    analysis: Dict[str, Any],
    tables: List[Dict[str, Any]],
    relationships: List[Dict[str, Any]],
    *,
    confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    endpoint_name: Optional[str] = None,
    progress_cb=None,
) -> Dict[str, Any]:
    """
    Enrich table classifications with a Foundation Model when available.

    Parameters
    ----------
    analysis : dict
        Output of ``parse_analysis()`` (contains ``table_classifications``).
    tables : list[dict]
        Parsed tables from ``parse_tables()`` — used for column names.
    relationships : list[dict]
        Parsed relationships — used for relationship context.
    confidence_threshold : float
        Tables below this heuristic confidence get AI classification.
    endpoint_name : str | None
        Override for ``FM_ENDPOINT_NAME`` env-var.
    progress_cb : callable | None
        Optional ``(fraction, message)`` callback for UI progress.

    Returns
    -------
    dict
        The *same* ``analysis`` dict, mutated in place with enrichment
        metadata and — when AI succeeds — updated classifications.
    """
    raw_endpoints = (
        endpoint_name
        or os.environ.get("FM_ENDPOINT_NAME", "")
    ).strip()
    classifications = analysis.get("table_classifications", [])

    # ── baseline: mark every table as heuristic ──────────────────────
    for tc in classifications:
        tc.setdefault("classification_method", "heuristic")
        tc["heuristic_classification"] = tc["classification"]
        tc["heuristic_confidence"] = tc["confidence"]

    # ── switch: is there an endpoint? ────────────────────────────────
    if not raw_endpoints:
        logger.info("FM_ENDPOINT_NAME not set — heuristic only.")
        analysis["enrichment"] = {
            "method": "heuristic_only",
            "reason": "no endpoint configured",
        }
        return analysis

    # Parse model roster (comma-separated)
    roster = _parse_model_roster(raw_endpoints)

    # ── filter ambiguous tables ──────────────────────────────────────
    ambiguous = [
        tc for tc in classifications
        if tc["confidence"] < confidence_threshold
    ]

    if not ambiguous:
        logger.info(
            "All tables >= %.0f%% confidence — AI enrichment skipped.",
            confidence_threshold * 100,
        )
        analysis["enrichment"] = {
            "method": "heuristic_sufficient",
            "roster": [m["name"] for m in roster],
            "threshold": confidence_threshold,
            "tables_enriched": 0,
        }
        return analysis

    # ── route to the right model ───────────────────────────────────
    selected = _select_model(roster, len(ambiguous))

    logger.info(
        "%d/%d tables below %.0f%% — AI classification via %s (%s).",
        len(ambiguous), len(classifications),
        confidence_threshold * 100,
        selected["name"], selected["role"],
    )

    # ── call with fallback chain ───────────────────────────────────
    fallback_order = _build_fallback_order(roster, selected)
    ai_results = None
    used_model = None
    last_error = None

    for model in fallback_order:
        try:
            ai_results = _classify_with_ai(
                model["name"], ambiguous, tables, relationships,
            )
            used_model = model
            break
        except Exception as exc:
            last_error = exc
            logger.warning(
                "Model %s failed (%s), trying next...",
                model["name"], exc,
            )

    if ai_results is None:
        logger.warning("All models failed — keeping heuristic.")
        analysis["enrichment"] = {
            "method": "heuristic_fallback",
            "roster": [m["name"] for m in roster],
            "error": str(last_error),
            "tables_attempted": len(ambiguous),
            "tables_enriched": 0,
        }
        return analysis

    # ── merge results ────────────────────────────────────────────────
    enriched_count = _merge_ai_results(classifications, ai_results)

    analysis["enrichment"] = {
        "method": "ai_enhanced",
        "model_used": used_model["name"],
        "model_role": used_model["role"],
        "roster": [m["name"] for m in roster],
        "threshold": confidence_threshold,
        "tables_attempted": len(ambiguous),
        "tables_enriched": enriched_count,
    }

    _update_summary(analysis)
    return analysis


# ════════════════════════════════════════════════════════════════════════
# Internal helpers
# ════════════════════════════════════════════════════════════════════════

# ── model roster & routing ────────────────────────────────────────

def _parse_model_roster(raw: str) -> List[Dict[str, str]]:
    """
    Parse comma-separated endpoint names into a roster.

    Single endpoint  →  [{name, role="all"}]
    Two endpoints    →  [{name, role="precision"}, {name, role="throughput"}]
    Three+           →  first=precision, last=throughput, middle=general
    """
    names = [n.strip() for n in raw.split(",") if n.strip()]
    if not names:
        return []
    if len(names) == 1:
        return [{"name": names[0], "role": "all"}]
    roster = [{"name": names[0], "role": "precision"}]
    for n in names[1:-1]:
        roster.append({"name": n, "role": "general"})
    roster.append({"name": names[-1], "role": "throughput"})
    return roster


def _select_model(
    roster: List[Dict[str, str]],
    batch_size: int,
) -> Dict[str, str]:
    """Pick the right model based on batch size."""
    if len(roster) == 1:
        return roster[0]
    if batch_size <= ROUTING_THRESHOLD:
        return roster[0]   # precision
    return roster[-1]      # throughput


def _build_fallback_order(
    roster: List[Dict[str, str]],
    selected: Dict[str, str],
) -> List[Dict[str, str]]:
    """Selected model first, then the rest as fallbacks."""
    order = [selected]
    for m in roster:
        if m["name"] != selected["name"]:
            order.append(m)
    return order


# ── classify pipeline ─────────────────────────────────────────────

def _classify_with_ai(
    endpoint_name: str,
    ambiguous: List[Dict[str, Any]],
    tables: List[Dict[str, Any]],
    relationships: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Build prompt → call endpoint → parse response."""
    prompt = _build_batch_prompt(ambiguous, tables, relationships)
    response_text = _call_endpoint(endpoint_name, SYSTEM_PROMPT, prompt)
    return _parse_response(response_text)


# ── prompt builder ───────────────────────────────────────────────────

def _build_batch_prompt(
    to_classify: List[Dict[str, Any]],
    tables_data: List[Dict[str, Any]],
    relationships: List[Dict[str, Any]],
) -> str:
    """Compact prompt with column names, types and relationship context."""
    by_name: Dict[str, Dict[str, Any]] = {
        t.get("name", ""): t for t in tables_data
    }

    sections: List[str] = []
    for tc in to_classify:
        name = tc["table_name"]
        meta = tc.get("metadata", {})

        # Column names + types (up to 25)
        detail = by_name.get(name, {})
        columns = detail.get("columns", [])
        if columns:
            col_desc = ", ".join(
                f"{c.get('name', '?')} ({c.get('dataType', '?')})"
                for c in columns[:25]
            )
            if len(columns) > 25:
                col_desc += f" ... +{len(columns) - 25} more"
        else:
            col_desc = f"{meta.get('columns', 0)} columns (names unavailable)"

        # Relationship context
        rels_out = [r for r in relationships if r.get("from_table") == name]
        rels_in = [r for r in relationships if r.get("to_table") == name]
        parts: List[str] = []
        if rels_out:
            parts.append(
                "Outgoing: "
                + ", ".join(
                    f"-> {r['to_table']} ({r.get('cardinality', 'M:1')})"
                    for r in rels_out
                )
            )
        if rels_in:
            parts.append(
                "Incoming: "
                + ", ".join(
                    f"<- {r['from_table']} ({r.get('cardinality', 'M:1')})"
                    for r in rels_in
                )
            )
        rel_desc = " | ".join(parts) if parts else "None (isolated)"

        sections.append(
            f"Table: {name}\n"
            f"Columns ({len(columns) or meta.get('columns', 0)}): {col_desc}\n"
            f"Measures: {meta.get('measures', 0)}\n"
            f"Relationships: {rel_desc}\n"
            f"Calculated columns: {meta.get('calculated_columns', 0)}\n"
            f"Has DATATABLE: {meta.get('has_datatable', False)}"
        )

    return (
        f"Classify the following {len(sections)} table(s):\n\n"
        + "\n\n---\n\n".join(sections)
    )


# ── endpoint call ────────────────────────────────────────────────────

def _call_endpoint(
    endpoint_name: str,
    system_prompt: str,
    user_prompt: str,
) -> str:
    """Call a Databricks Foundation Model endpoint via the SDK."""
    try:
        from databricks.sdk import WorkspaceClient
        from databricks.sdk.service.serving import ChatMessage, ChatMessageRole
    except ImportError as exc:
        raise RuntimeError(
            "databricks-sdk is required for AI classification — "
            "add it to requirements.txt."
        ) from exc

    w = WorkspaceClient()

    messages = [
        ChatMessage(role=ChatMessageRole.SYSTEM, content=system_prompt),
        ChatMessage(role=ChatMessageRole.USER, content=user_prompt),
    ]

    # Try with temperature=0 first; some models (e.g. Anthropic on
    # Databricks) reject the temperature parameter entirely.
    try:
        response = w.serving_endpoints.query(
            name=endpoint_name,
            messages=messages,
            temperature=0,
            max_tokens=4096,
        )
    except Exception as temp_err:
        if "temperature" in str(temp_err).lower():
            logger.info(
                "Model %s does not support temperature — retrying without it.",
                endpoint_name,
            )
            response = w.serving_endpoints.query(
                name=endpoint_name,
                messages=messages,
                max_tokens=4096,
            )
        else:
            raise

    # Extract text — handle both SDK object and raw dict
    result = response.as_dict() if hasattr(response, "as_dict") else response
    if isinstance(result, dict):
        choices = result.get("choices", [])
        if choices:
            return choices[0].get("message", {}).get("content", "")

    raise ValueError(f"Unexpected response structure from {endpoint_name}")


# ── response parser ──────────────────────────────────────────────────

def _parse_response(text: str) -> List[Dict[str, Any]]:
    """Parse the LLM JSON response with defensive handling."""
    cleaned = text.strip()

    # Strip optional markdown code fences
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
        cleaned = cleaned.strip()

    data = json.loads(cleaned)

    # Some models wrap the array in an object
    if isinstance(data, dict):
        for key in ("classifications", "tables", "results"):
            if key in data and isinstance(data[key], list):
                data = data[key]
                break
        else:
            data = [data]

    if not isinstance(data, list):
        raise ValueError(f"Expected JSON array, got {type(data).__name__}")

    validated: List[Dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            continue

        name = item.get("table_name", "")
        classification = str(item.get("classification", "")).upper().strip()
        confidence = item.get("confidence", 0.5)
        reasoning = str(item.get("reasoning", ""))

        if not name or classification not in VALID_CLASSIFICATIONS:
            logger.warning(
                "Skipping invalid AI result: table=%r classification=%r",
                name, classification,
            )
            continue

        validated.append({
            "table_name": name,
            "classification": classification,
            "confidence": round(max(0.50, min(0.98, float(confidence))), 2),
            "reasoning": reasoning,
        })

    return validated


# ── merge + summary ──────────────────────────────────────────────────

def _merge_ai_results(
    classifications: List[Dict[str, Any]],
    ai_results: List[Dict[str, Any]],
) -> int:
    """Merge AI results into the classification list.  Returns enriched count."""
    ai_map = {r["table_name"]: r for r in ai_results}
    enriched = 0

    for tc in classifications:
        ai = ai_map.get(tc["table_name"])
        if ai:
            tc["classification"] = ai["classification"]
            tc["confidence"] = ai["confidence"]
            tc["classification_method"] = "ai"
            tc["ai_reasoning"] = ai.get("reasoning", "")
            enriched += 1

    return enriched


def _update_summary(analysis: Dict[str, Any]) -> None:
    """Recalculate summary counts after AI enrichment."""
    classifications = analysis.get("table_classifications", [])
    counts = Counter(c["classification"] for c in classifications)

    for target in ("summary", "model_metrics"):
        section = analysis.get(target)
        if not isinstance(section, dict):
            continue
        section["fact_tables"] = counts.get("FACT", 0)
        section["dimension_tables"] = counts.get("DIMENSION", 0)
        section["calculation_tables"] = counts.get("CALCULATION", 0)
        section["bridge_tables"] = counts.get("BRIDGE", 0)
        section["parameter_tables"] = counts.get("PARAMETER", 0)

    metrics = analysis.get("model_metrics")
    if isinstance(metrics, dict):
        metrics["classification_distribution"] = dict(counts)
