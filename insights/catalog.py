#!/usr/bin/env python3
"""
Plain-language catalog for findings.

Every technical finding produced by the parsers and the scoring engine is
translated here into words a report owner understands:

    title   what is happening (singular / plural form, ``{n}`` = count)
    why     why it matters
    how     how to fix it
    effort  rough size of the fix

The technical code stays attached to each action so experts can still trace
it back to the detailed tabs.  Add a new entry here when a parser gets a new
finding code; unknown codes fall back to the parser's own wording.

The texts below are the base (English) wording. The user interface is in
Spanish: ``catalog_es.py`` holds the translations, applied at import time
(see ``_apply_translations`` at the end). APP_LANG=en keeps the English finding texts.
"""

import os

from typing import Dict

# ---- areas ---------------------------------------------------------------
MODEL = "Modelo de datos"
DAX = "Medidas (DAX)"
REPORT = "Informe"
SOURCES = "Orígenes de datos"
GOVERNANCE = "Seguridad y gobierno"

AREAS = [MODEL, DAX, REPORT, SOURCES, GOVERNANCE]

# ---- severities ----------------------------------------------------------
HIGH, MEDIUM, LOW = "Alta", "Media", "Baja"
SEVERITIES = [HIGH, MEDIUM, LOW]
SEVERITY_RANK = {HIGH: 3, MEDIUM: 2, LOW: 1}
SEVERITY_ICON = {HIGH: "\U0001f534", MEDIUM: "\U0001f7e0", LOW: "\U0001f535"}
SEVERITY_HELP = {
    HIGH: "Algo está roto o perjudica claramente el rendimiento. Arréglalo primero.",
    MEDIUM: "Merece la pena arreglarlo: afecta a la velocidad, al tamaño o a la fiabilidad de las cifras.",
    LOW: "Buenas prácticas y orden. Arréglalo cuando tengas tiempo.",
}

# Map the many technical severity scales onto three plain levels
TECH_SEVERITY = {
    "CRITICAL": HIGH, "HIGH": HIGH,
    "WARNING": MEDIUM, "MEDIUM": MEDIUM,
    "INFO": LOW, "LOW": LOW,
}

# ---- effort --------------------------------------------------------------
QUICK, MODERATE, LARGER = "Arreglo rápido", "Esfuerzo moderado", "Cambio grande"
EFFORT_RANK = {QUICK: 1, MODERATE: 2, LARGER: 3}


def _e(area, severity, one, many, why, how, effort=MODERATE) -> Dict[str, object]:
    return {"area": area, "severity": severity, "title": (one, many), "why": why, "how": how, "effort": effort}


# ============================================================================
# Usage / references (parse_references)
# ============================================================================
REFERENCES: Dict[str, dict] = {
    "UNUSED_MEASURES": _e(
        DAX, MEDIUM,
        "1 measure is not used anywhere: you can delete it",
        "{n} measures are not used anywhere: you can delete them",
        "They do not appear in any visual, filter or other measure. Unused measures make the model "
        "harder to understand and to maintain.",
        "Check the list, confirm no other report connected to this model uses them, and delete them "
        "in Power BI Desktop.",
        QUICK),
    "UNUSED_COLUMNS": _e(
        MODEL, MEDIUM,
        "1 column is never used: removing it makes the model smaller",
        "{n} columns are never used: removing them makes the model smaller and faster",
        "Every column takes memory and refresh time, even when nobody uses it. Hiding a column does "
        "not save anything.",
        "Remove the columns in Power Query (do not just hide them), after confirming no other report "
        "connected to this model uses them.",
        QUICK),
    "BROKEN_FIELDS": _e(
        REPORT, HIGH,
        "1 report field points to something that no longer exists",
        "{n} report fields point to things that no longer exist",
        "The field was renamed or deleted in the model. Visuals, filters or bookmarks using it show "
        "errors or empty values to users.",
        "Open the affected pages and replace or remove the field, or restore the renamed object in the model.",
        QUICK),
    "CYCLES": _e(
        DAX, HIGH,
        "1 group of measures depends on itself in a loop",
        "{n} groups of measures depend on themselves in a loop",
        "Measures that reference each other in a circle cannot be calculated and will show errors.",
        "Break the loop so that each measure only uses measures that do not use it back.",
        MODERATE),
    "DUPLICATES": _e(
        DAX, MEDIUM,
        "1 group of measures repeats the same logic",
        "{n} groups of measures repeat the same logic",
        "When the logic changes, every copy must be updated. Copies drift apart and end up giving "
        "different numbers for the same thing.",
        "Keep one base measure and make the others reference it, or delete the copies.",
        MODERATE),
}

# ============================================================================
# DAX anti-patterns (dax_lexer.ANTIPATTERNS)
# ============================================================================
DAX_PATTERNS: Dict[str, dict] = {
    "DAX001": _e(DAX, HIGH,
                 "1 measure filters an entire table, which is slow",
                 "{n} measures filter an entire table, which is slow",
                 "Filtering a whole table makes Power BI scan every row and column. On large tables this "
                 "is one of the most common causes of slow visuals.",
                 "Filter only the column you need, for example CALCULATE([Sales], 'Product'[Color] = \"Red\")."),
    "DAX002": _e(DAX, HIGH,
                 "1 measure runs a loop inside another loop",
                 "{n} measures run a loop inside another loop",
                 "Nested iterators (SUMX inside SUMX...) multiply the work row by row and make reports slow.",
                 "Calculate the inner part once in a variable (VAR) or in a separate measure."),
    "DAX003": _e(DAX, MEDIUM,
                 "1 complex measure repeats calculations instead of using variables",
                 "{n} complex measures repeat calculations instead of using variables",
                 "The same piece of logic is computed several times: slower and harder to read.",
                 "Store repeated parts in variables with VAR ... RETURN."),
    "DAX004": _e(DAX, MEDIUM,
                 "1 measure uses deeply nested IFs",
                 "{n} measures use deeply nested IFs",
                 "Long chains of IF are hard to read and it is easy to introduce mistakes when changing them.",
                 "Rewrite them with SWITCH(TRUE(), condition1, result1, condition2, result2, ...)."),
    "DAX005": _e(DAX, LOW,
                 "1 measure divides with '/' instead of DIVIDE",
                 "{n} measures divide with '/' instead of DIVIDE",
                 "When the denominator is zero, users see an error or 'Infinity' instead of a blank.",
                 "Use DIVIDE(numerator, denominator).", QUICK),
    "DAX006": _e(DAX, MEDIUM,
                 "1 measure hides errors with IFERROR / ISERROR",
                 "{n} measures hide errors with IFERROR / ISERROR",
                 "These functions slow down calculations and can hide real data problems.",
                 "Prevent the error instead, for example with DIVIDE or a condition that checks the input."),
    "DAX007": _e(DAX, MEDIUM,
                 "1 measure sums over a filtered table (SUMX(FILTER(...)))",
                 "{n} measures sum over a filtered table (SUMX(FILTER(...)))",
                 "This pattern is usually slower than letting CALCULATE apply the filter.",
                 "Use CALCULATE(SUM(...), <condition on a column>)."),
    "DAX008": _e(DAX, LOW,
                 "1 measure counts distinct values the long way",
                 "{n} measures count distinct values the long way",
                 "COUNTROWS(VALUES(...)) gives the same result as DISTINCTCOUNT but is less clear.",
                 "Use DISTINCTCOUNT(Table[Column]).", QUICK),
    "DAX009": _e(DAX, LOW,
                 "1 measure has no number format",
                 "{n} measures have no number format",
                 "Users see raw numbers (too many decimals, no %, no currency) and each visual may show "
                 "them differently.",
                 "Set a format on each measure (for example #,0 or 0.0%) in the measure properties.", QUICK),
    "DAX010": _e(DAX, MEDIUM,
                 "1 measure removes filters it does not need to",
                 "{n} measures remove filters they do not need to",
                 "Extra ALL / REMOVEFILTERS make the calculation slower and its result harder to predict.",
                 "Remove the extra ALL: a condition on a column inside CALCULATE already replaces that filter."),
    "CC001": _e(MODEL, LOW,
                "1 calculated column could be created in Power Query instead",
                "{n} calculated columns could be created in Power Query instead",
                "Columns created in Power Query (or in the source) compress better and do not need to be "
                "recalculated after every refresh.",
                "Move the logic to Power Query or to the source (for example a SQL view)."),
    "CC002": _e(MODEL, MEDIUM,
                "1 calculated column should probably be a measure",
                "{n} calculated columns should probably be measures",
                "They store a value for every row (using memory) but are never used to slice, filter or "
                "relate data.",
                "Replace them with measures."),
}

# ============================================================================
# Model structure (parse_model_structure)
# ============================================================================
STRUCTURE: Dict[str, dict] = {
    "ST-TBL-01": _e(MODEL, MEDIUM,
                    "Auto date/time is on and creates hidden date tables",
                    "Auto date/time is on and creates hidden date tables",
                    "Power BI adds a hidden date table for every date column, which increases the model size.",
                    "Turn it off in Power BI Desktop (File > Options > Current file > Data load > Time "
                    "intelligence) and use one shared date table.", QUICK),
    "ST-MDL-01": _e(MODEL, LOW,
                    "Users can create their own totals by dragging columns (implicit measures)",
                    "Users can create their own totals by dragging columns (implicit measures)",
                    "Users can drag numeric columns into visuals and get sums or averages that may be wrong, "
                    "for example a sum of prices.",
                    "Enable 'Discourage implicit measures' in the model properties and provide explicit measures.",
                    QUICK),
    "ST-TBL-02": _e(MODEL, MEDIUM,
                    "No table is marked as the date table",
                    "No table is marked as the date table",
                    "Time calculations such as year-to-date or previous year may give wrong results.",
                    "Mark your calendar table as a date table (Table tools > Mark as date table).", QUICK),
    "ST-SEC-01": _e(GOVERNANCE, MEDIUM,
                    "Some security roles do not restrict any data",
                    "Some security roles do not restrict any data",
                    "Members of these roles can see all rows, which may not be what was intended.",
                    "Add filters to these roles, or delete them if they are not needed."),
    "ST-COL-01": _e(MODEL, MEDIUM,
                    "1 relationship uses a text key",
                    "{n} relationships use text keys",
                    "Text keys use more memory and make relationships slower than whole-number keys.",
                    "Use whole-number keys (surrogate keys) for relationships.", LARGER),
    "ST-COL-02": _e(MODEL, LOW,
                    "1 date column also stores the time",
                    "{n} date columns also store the time",
                    "Storing a time that is never used increases size and can break the link with the date table.",
                    "Change the column type to Date in Power Query.", QUICK),
    "ST-COL-03": _e(MODEL, LOW,
                    "1 decimal column is always shown without decimals",
                    "{n} decimal columns are always shown without decimals",
                    "Storing decimals that are never shown wastes memory.",
                    "Change the type to Whole number or Fixed decimal number.", QUICK),
    "ST-COL-04": _e(MODEL, LOW,
                    "1 money column uses the generic decimal type",
                    "{n} money columns use the generic decimal type",
                    "The Fixed decimal number type is more precise and more compact for currency.",
                    "Change the type to Fixed decimal number.", QUICK),
    "ST-COL-05": _e(MODEL, LOW,
                    "1 ID column is added up by default",
                    "{n} ID columns are added up by default",
                    "Users dragging the column into a visual see a meaningless total of IDs.",
                    "Set 'Summarize by' to None on ID and key columns.", QUICK),
    "ST-COL-06": _e(MODEL, LOW,
                    "Some columns are repeated in several tables",
                    "Some columns are repeated in several tables",
                    "Users do not know which copy to use, and the copies waste memory.",
                    "Keep the attribute only in its dimension table."),
    "ST-COL-07": _e(MODEL, MEDIUM,
                    "1 unused column probably has many distinct values (expensive)",
                    "{n} unused columns probably have many distinct values (expensive)",
                    "Columns like IDs, timestamps or free text are the most expensive in memory.",
                    "Remove them in Power Query if they are not needed.", QUICK),
    "ST-COL-08": _e(MODEL, LOW,
                    "Hidden columns still build browse hierarchies",
                    "Hidden columns still build browse hierarchies in {n} tables",
                    "This adds memory and processing for columns nobody browses.",
                    "Set 'Available in MDX' to false on hidden columns.", QUICK),
    "ST-COL-09": _e(MODEL, HIGH,
                    "1 column sorts by a column that does not exist",
                    "{n} columns sort by a column that does not exist",
                    "Sorting fails and the model may not load correctly.",
                    "Fix the 'Sort by column' setting of these columns.", QUICK),
    "ST-HIE-01": _e(MODEL, HIGH,
                    "1 hierarchy uses columns that do not exist",
                    "{n} hierarchies use columns that do not exist",
                    "These hierarchies are broken for users.",
                    "Update or remove the missing hierarchy levels.", QUICK),
    "ST-CG-01": _e(MODEL, MEDIUM,
                   "1 calculation group is empty",
                   "{n} calculation groups are empty",
                   "An empty calculation group does nothing but can confuse users and slow queries.",
                   "Add calculation items or delete the group.", QUICK),
    "ST-FP-01": _e(REPORT, HIGH,
                   "1 field parameter points to fields that no longer exist",
                   "{n} field parameters point to fields that no longer exist",
                   "Users who pick those options get errors.",
                   "Update the field parameter with the current field names.", QUICK),
}

# ============================================================================
# Power Query (parse_power_query.FINDINGS)
# ============================================================================
POWER_QUERY: Dict[str, dict] = {
    "PQ001": _e(SOURCES, MEDIUM,
                "1 query loads data into memory too early (Buffer)",
                "{n} queries load data into memory too early (Buffer)",
                "After a buffer step the database can no longer do the work, so refreshes get slower.",
                "Remove Table.Buffer / List.Buffer unless it is really needed.", QUICK),
    "PQ002": _e(SOURCES, MEDIUM,
                "1 query calls a function row by row",
                "{n} queries call a function row by row",
                "Calling a function or another query for every row makes refreshes very slow.",
                "Do the calculation in the source (for example a SQL view) or use a merge instead."),
    "PQ003": _e(SOURCES, MEDIUM,
                "1 query combines data from different sources",
                "{n} queries combine data from different sources",
                "The sources cannot do the join, so all the data is downloaded and combined locally: "
                "slow refreshes.",
                "Combine the data in the source system, or keep both sides in the same source.", LARGER),
    "PQ004": _e(SOURCES, MEDIUM,
                "1 custom SQL query blocks later optimizations",
                "{n} custom SQL queries block later optimizations",
                "Without EnableFolding=true, the steps after the SQL run locally instead of in the database.",
                "Add [EnableFolding=true] to Value.NativeQuery.", QUICK),
    "PQ005": _e(SOURCES, LOW,
                "1 helper query is not used anymore",
                "{n} helper queries are not used anymore",
                "Leftover queries make the model harder to understand.",
                "Delete them.", QUICK),
    "PQ006": _e(SOURCES, LOW,
                "1 query has a very long list of steps",
                "{n} queries have a very long list of steps",
                "Long queries are hard to maintain and are often slow to refresh.",
                "Move transformations to the source or split the query into smaller staging queries."),
    "PQ007": _e(SOURCES, LOW,
                "1 loaded query is reused by other queries",
                "{n} loaded queries are reused by other queries",
                "Each reuse runs the query again during refresh.",
                "Create a staging (not loaded) query and reference it from both."),
}

# ============================================================================
# Storage modes (parse_storage.FINDINGS)
# ============================================================================
STORAGE: Dict[str, dict] = {
    "SM001": _e(SOURCES, LOW,
                "The model mixes storage modes (Import and DirectQuery)",
                "The model mixes storage modes (Import and DirectQuery)",
                "Mixing modes is fine when intended, but it can limit relationships and slow down visuals.",
                "Check that each table uses the storage mode you intended."),
    "SM002": _e(SOURCES, MEDIUM,
                "1 relationship connects an Import table with a DirectQuery table",
                "{n} relationships connect Import tables with DirectQuery tables",
                "These relationships are 'limited': slower and with some restrictions.",
                "Set the Import side (usually the dimension) to Dual mode.", QUICK),
    "SM003": _e(SOURCES, MEDIUM,
                "1 aggregation table is visible to users",
                "{n} aggregation tables are visible to users",
                "Users may use the summary table directly and get confused; Power BI uses it automatically.",
                "Hide the aggregation tables.", QUICK),
    "SM004": _e(SOURCES, MEDIUM,
                "1 aggregation is set up on a detail table that is not DirectQuery",
                "{n} aggregations are set up on detail tables that are not DirectQuery",
                "User-defined aggregations only work when the detail table is in DirectQuery mode.",
                "Switch the detail table to DirectQuery or remove the aggregation."),
    "SM005": _e(SOURCES, LOW,
                "Incremental refresh parameters exist but are not used",
                "Incremental refresh parameters exist but are not used",
                "RangeStart / RangeEnd are defined but no table uses incremental refresh.",
                "Set up incremental refresh or delete the parameters.", QUICK),
    "SM006": _e(SOURCES, MEDIUM,
                "1 incremental refresh does not filter by date range",
                "{n} incremental refreshes do not filter by date range",
                "Each partition may load all the data, which duplicates rows and slows refresh.",
                "Filter the query with RangeStart (>=) and RangeEnd (<).", QUICK),
    "SM007": _e(SOURCES, MEDIUM,
                "1 table uses incremental refresh on a source that cannot filter",
                "{n} tables use incremental refresh on a source that cannot filter",
                "Every partition reads the whole source, so refresh is not faster.",
                "Use a source that supports query folding (a database) for these tables.", LARGER),
    "SM008": _e(SOURCES, MEDIUM,
                "Incremental refresh parameters have the wrong type",
                "Incremental refresh parameters have the wrong type",
                "RangeStart / RangeEnd must be Date/Time parameters, otherwise incremental refresh does not work.",
                "Change both parameters to type Date/Time.", QUICK),
}

# ============================================================================
# Scoring engine issues, keyed by their label in scoring/rules.yaml
# ============================================================================
SCORING: Dict[str, dict] = {
    # Model health
    "No relationships defined between tables": _e(
        MODEL, HIGH, "Tables are not connected to each other", "Tables are not connected to each other",
        "Without relationships, filters do not flow between tables and totals can be wrong.",
        "Create relationships from your main (fact) tables to the lookup (dimension) tables.", LARGER),
    "Unconnected tables (excluding intentional)": _e(
        MODEL, MEDIUM, "1 table is not connected to the rest of the model",
        "{n} tables are not connected to the rest of the model",
        "Filters on other tables do not affect them, so visuals mixing them can show wrong numbers.",
        "Connect them with a relationship, or delete them if they are not needed."),
    "No fact table identified": _e(
        MODEL, MEDIUM, "No table looks like a main transactions (fact) table",
        "No table looks like a main transactions (fact) table",
        "Without a clear fact table, the model is harder to understand and to query efficiently.",
        "Organise the model as a star: one table with the numbers surrounded by lookup tables.", LARGER),
    "Multiple fact tables without shared dimensions": _e(
        MODEL, MEDIUM, "Several fact tables do not share lookup tables",
        "Several fact tables do not share lookup tables",
        "You cannot compare their numbers in the same visual using a common filter (date, product...).",
        "Connect the fact tables to shared dimension tables such as Date or Customer.", LARGER),
    "Many-to-many relationship": _e(
        MODEL, MEDIUM, "1 relationship is many-to-many", "{n} relationships are many-to-many",
        "They can produce unexpected totals and are slower than one-to-many relationships.",
        "Make one side unique, or use a bridge table between the two tables."),
    "Bidirectional cross-filter relationship": _e(
        MODEL, MEDIUM, "1 relationship filters in both directions", "{n} relationships filter in both directions",
        "Two-way filters can give ambiguous results and slow down reports.",
        "Set them to single direction; if a measure needs it, use CROSSFILTER inside that measure.", QUICK),
    "Inactive relationship without documented USERELATIONSHIP": _e(
        MODEL, LOW, "1 inactive relationship is never used", "{n} inactive relationships are never used",
        "Inactive relationships only work when a measure activates them; otherwise they are clutter.",
        "Use them in measures with USERELATIONSHIP, or delete them.", QUICK),
    "String-typed relationship key (should be integer surrogate)": STRUCTURE["ST-COL-01"],
    "Calculated column in fact table": _e(
        MODEL, MEDIUM, "1 calculated column sits in a large fact table",
        "{n} calculated columns sit in large fact tables",
        "Fact tables are the biggest tables, so calculated columns there use a lot of memory.",
        "Move the logic to Power Query or the source, or replace the columns with measures."),
    "Ambiguous table classification (naming convention issue)": _e(
        MODEL, LOW, "1 table has an unclear role", "{n} tables have an unclear role",
        "It is hard to tell whether they hold transactions (facts) or descriptions (dimensions).",
        "Use clear names, for example 'Fact Sales' or 'Dim Customer'.", QUICK),
    # DAX quality (only used when the DAX anti-pattern analysis is not available)
    "FILTER() over full table (use column filter instead)": DAX_PATTERNS["DAX001"],
    "Complex measure without VAR (risk of double evaluation)": DAX_PATTERNS["DAX003"],
    "Nested iterator functions (SUMX inside SUMX)": DAX_PATTERNS["DAX002"],
    "Measure without explicit format string": DAX_PATTERNS["DAX009"],
    "Duplicate measure logic (consolidate into base measure)": REFERENCES["DUPLICATES"],
    "Measure defined outside _Measures table": _e(
        DAX, LOW, "1 measure is stored outside the measures table",
        "{n} measures are stored outside the measures table",
        "Measures spread over many tables are hard to find for report builders.",
        "Move them to a dedicated measures table (for example '_Measures').", QUICK),
    # Report design
    "Excessive visuals per page": _e(
        REPORT, MEDIUM, "1 page has too many visuals", "{n} pages have too many visuals",
        "Each visual runs its own query: crowded pages load slowly and are hard to read.",
        "Keep about 8 visuals or fewer per page and move details to drill-through pages."),
    "Slicer bound to fact table column (use dimension instead)": _e(
        REPORT, MEDIUM, "1 slicer uses a column from a large fact table",
        "{n} slicers use columns from large fact tables",
        "Slicers on big tables are slow and can show incomplete lists of values.",
        "Use the same column from the lookup (dimension) table instead.", QUICK),
    "Hidden visual still consuming query budget": _e(
        REPORT, LOW, "1 hidden visual still runs queries", "{n} hidden visuals still run queries",
        "Hidden visuals are still calculated and slow down the page.",
        "Delete hidden visuals that are no longer needed.", QUICK),
    "Heavy measure repeated across many visuals on same page": _e(
        REPORT, LOW, "A heavy measure is repeated in many visuals of one page",
        "Heavy measures are repeated in many visuals on {n} pages",
        "The same expensive calculation runs many times when the page opens.",
        "Show it in fewer visuals or simplify the measure."),
    "Detail tables shown inline (use drillthrough instead)": _e(
        REPORT, LOW, "Detail tables are shown on summary pages", "Detail tables are shown on summary pages",
        "Large detail tables slow down the page and distract from the key numbers.",
        "Move the details to a drill-through page."),
    # Governance
    "No RLS defined on model with potentially sensitive data": _e(
        GOVERNANCE, MEDIUM, "There is no row-level security", "There is no row-level security",
        "Everyone with access to the report sees all rows. Check whether the data is sensitive.",
        "Define security roles that limit the rows each user can see.", LARGER),
    "Too many static RLS roles (consider dynamic RLS)": _e(
        GOVERNANCE, LOW, "There are many fixed security roles", "There are many fixed security roles",
        "One role per region/team is hard to maintain as people change.",
        "Use one dynamic role based on the user's login (USERPRINCIPALNAME) and a mapping table.", LARGER),
    "RLS filter on string column (use integer key instead)": _e(
        GOVERNANCE, LOW, "1 security filter uses a text column", "{n} security filters use text columns",
        "Filters on text columns are slower than on numeric keys.",
        "Filter on a numeric key column instead."),
    "Table name does not follow fact_/dim_/bridge_ convention": _e(
        GOVERNANCE, LOW, "1 table does not follow the naming convention",
        "{n} tables do not follow the naming convention",
        "Consistent names make the model easier to navigate for everyone.",
        "Rename the tables following your naming standard.", QUICK),
    "Most measures lack description (documentation gap)": _e(
        GOVERNANCE, LOW, "Most measures have no description", "Most measures have no description",
        "Report users and developers cannot tell what each measure means.",
        "Add descriptions to measures: they appear as tooltips in the field list."),
    "Report has no identified owner in metadata": _e(
        GOVERNANCE, LOW, "The report has no identified owner", "The report has no identified owner",
        "Nobody is accountable for questions, changes or access requests.",
        "Record an owner for the report.", QUICK),
}


# ============================================================================
# Strengths: scoring bonuses (rules.yaml) in plain language
# ============================================================================
STRENGTHS: Dict[str, str] = {
    "clean_dimensional_model": "The model follows a clear star structure (facts + lookup tables)",
    "bridge_tables_present": "Many-to-many cases are solved with bridge tables",
    "high_classification_confidence": "Every table has a clear role",
    "all_measures_in_dedicated_table": "All measures are organised in a dedicated measures table",
    "var_usage_rate": "Complex measures use variables (VAR), which keeps them fast and readable",
    "summary_plus_drillthrough_pattern": "Summary pages with drill-through to details",
    "slicers_from_dimensions_only": "Slicers use lookup (dimension) tables",
    "dynamic_rls_implemented": "Row-level security adapts to each user automatically",
    "consistent_naming": "Tables follow a consistent naming convention",
}


def _apply_translations() -> None:
    """Replace the base wording with the Spanish texts of ``catalog_es`` (in place)."""
    if os.environ.get("APP_LANG", "es").lower().startswith("en"):
        return
    try:
        from . import catalog_es as ES
    except Exception:  # never break the app because of a translation file
        return
    sections = {"REFERENCES": REFERENCES, "DAX_PATTERNS": DAX_PATTERNS, "STRUCTURE": STRUCTURE,
                "POWER_QUERY": POWER_QUERY, "STORAGE": STORAGE, "SCORING": SCORING}
    for name, texts in ES.TEXTS.items():
        target = sections.get(name, {})
        for code, (one, many, why, how) in texts.items():
            entry = target.get(code)
            if entry is not None:
                entry.update({"title": (one, many), "why": why, "how": how})
    STRENGTHS.update(ES.STRENGTHS)


_apply_translations()


def strength_label(key: str) -> str:
    return STRENGTHS.get(key, key.replace("_", " ").capitalize())


def title_for(entry: dict, n: int) -> str:
    one, many = entry["title"]
    return (one if n == 1 else many).format(n=n)
