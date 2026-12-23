#!/usr/bin/env python3
"""
Shared project-discovery and analysis-pipeline logic.

This module is the single source of truth for:
- Locating a Power BI semantic model inside an arbitrary folder layout.
- Discovering one or more projects inside a source directory.
- Running the full parse → validate → score → document pipeline for a
  single project.

Both the CLI entry point (``main.py``) and the Streamlit app (``app.py``)
import from here instead of maintaining their own copies.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from parsers.parse_tables import parse_tables
from parsers.parse_relationships import parse_relationships
from parsers.parse_measures import parse_measures
from parsers.parse_pages import parse_pages, PageParser
from parsers.parse_references import parse_references
from parsers.parse_datasources import parse_datasources
from parsers.parse_power_query import parse_power_query
from parsers.parse_storage import parse_storage
from parsers.parse_lineage import parse_lineage
from parsers.parse_analysis import parse_analysis
from parsers.parse_column_usage import parse_column_usage
from parsers.parse_model_structure import parse_model_structure
from parsers.validation import validate_parse_results

# Optional AI enrichment (Foundation Model classification of ambiguous tables).
# The pipeline never depends on it: if unavailable, heuristic results are kept.
try:
    from enrichment import enrich_classifications
    ENRICHMENT_AVAILABLE = True
except ImportError:
    ENRICHMENT_AVAILABLE = False

# Visualizers need matplotlib/networkx/pyvis. If they are missing the docs are
# still generated, just without charts.
try:
    from visualizers.relationship_graph import create_relationship_graph
    from visualizers.measure_dependency import create_measure_dependency_dag
    from visualizers.complexity_heatmap import create_complexity_heatmap
    from visualizers.schema_distribution import create_schema_distribution
    from visualizers.datatype_distribution import create_datatype_distribution
    VISUALIZERS_AVAILABLE = True
except ImportError:
    VISUALIZERS_AVAILABLE = False

from scoring.engine import ScoringEngine

from report.technical_documentation_generator import TechnicalDocumentationGenerator
from report.extended_documentation_generator import ExtendedDocumentationGenerator
from report.compliance_report_generator import ComplianceReportGenerator

# Resolve project root so that intra-package imports work regardless of cwd
PROJECT_ROOT = Path(__file__).resolve().parent

# Signature: progress_cb(fraction_complete: float, message: str) -> None
ProgressCallback = Callable[[float, str], None]


# ============================================================================
# Project discovery
# ============================================================================

def find_semantic_model_dir(project_path: Path) -> Optional[Path]:
    """
    Finds the SemanticModel/definition directory.

    Handles:
    - Direct path to .SemanticModel folder
    - Path to parent containing .SemanticModel folders
    - Path to .pbip folder (extracted) that contains *.SemanticModel/*
    """
    # Case 1: Direct .SemanticModel folder
    if project_path.is_dir() and project_path.name.endswith(".SemanticModel"):
        definition_dir = project_path / "definition"
        if definition_dir.exists():
            return definition_dir

    # Case 2: Parent folder containing .SemanticModel folders
    if project_path.is_dir():
        for item in project_path.iterdir():
            if item.is_dir() and item.name.endswith(".SemanticModel"):
                definition_dir = item / "definition"
                if definition_dir.exists():
                    return definition_dir

    # Case 3: Fallback - any folder/definition with TMDL files
    if project_path.is_dir():
        for item in project_path.iterdir():
            if item.is_dir():
                definition_dir = item / "definition"
                if definition_dir.exists() and any(definition_dir.glob("*.tmdl")):
                    return definition_dir

    return None


def get_pbip_projects(source_path: Path) -> list[Path]:
    """
    Get list of projects to process.

    Handles structures:
    1) RecursosFuente/
       ├── Project1.SemanticModel/
       ├── Project1.Report/
       ├── Project2.SemanticModel/
       └── Project2.Report/

    2) Project.pbip/ (folder - extracted)
       ├── Project.SemanticModel/
       └── Project.Report/

    3) Direct path to a .SemanticModel folder
    """
    projects: list[Path] = []

    if not source_path.exists():
        return projects

    # If a direct .SemanticModel folder is provided, process it
    if source_path.is_dir() and source_path.name.endswith(".SemanticModel"):
        return [source_path]

    # If a directory is provided, scan for *.SemanticModel folders
    if source_path.is_dir():
        for item in source_path.iterdir():
            if item.is_dir() and item.name.endswith(".SemanticModel"):
                projects.append(item)

        # If none found, scan for extracted .pbip folders
        if not projects:
            for item in source_path.iterdir():
                if item.is_dir() and item.name.endswith(".pbip"):
                    projects.append(item)

        # If the source itself is an extracted .pbip folder
        if source_path.name.endswith(".pbip"):
            projects.append(source_path)

    return projects


def clean_project_name(path: Path) -> str:
    """Normalize project name for output folder."""
    return path.name.replace(".pbip", "").replace(".SemanticModel", "")


# ============================================================================
# Pipeline runner (called per project)
# ============================================================================

def run_pipeline(
    project_root: Path,
    output_base: Path,
    progress_cb: Optional[ProgressCallback] = None,
) -> Dict[str, Any]:
    """
    Execute the full analysis pipeline for a single project.

    Returns a dict with all result paths and parsed data, or raises on fatal error.
    """
    project_name = clean_project_name(project_root)
    tmdl_dir = find_semantic_model_dir(project_root)
    if tmdl_dir is None:
        raise FileNotFoundError(f"No SemanticModel/definition found in {project_root.name}")

    tmdl_files = list(tmdl_dir.glob("*.tmdl"))
    if not tmdl_files:
        raise FileNotFoundError(f"No TMDL files in {tmdl_dir}")

    output_dir = output_base / project_name
    data_dir = output_dir / "data"
    reports_dir = output_dir / "reports"
    graphs_dir = output_dir / "graphs"
    data_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(exist_ok=True)
    graphs_dir.mkdir(exist_ok=True)

    total_steps = 15
    step = 0

    def _advance(msg: str):
        nonlocal step
        step += 1
        if progress_cb:
            progress_cb(step / total_steps, msg)

    # --- STEP 1: Parsers --------------------------------------------------
    _advance("Leyendo relaciones...")
    relationships = parse_relationships(str(tmdl_dir), str(data_dir / "relationships.json"))

    # Pages parsing root depends on how the project was provided
    # - If given *.SemanticModel, its parent should contain *.Report
    # - If given extracted *.pbip folder, the folder itself should contain *.Report
    if project_root.name.endswith(".SemanticModel"):
        pages_root = project_root.parent
    else:
        pages_root = project_root

    _advance("Leyendo páginas del informe...")
    pages = parse_pages(str(pages_root), str(data_dir / "pages.json"), project_name)

    _advance("Leyendo medidas...")
    measures_result = parse_measures(str(tmdl_dir), str(data_dir / "measures.json"), pages=pages)
    measures = measures_result.measures

    _advance("Leyendo tablas...")
    tables = parse_tables(str(tmdl_dir), str(data_dir / "tables.json"), relationships=relationships, measures=measures)

    _advance("Buscando dónde se usa cada columna y medida...")
    report_dir = PageParser(str(pages_root), project_name).report_dir
    references, reference_graph = parse_references(str(tmdl_dir), report_dir, tables, relationships, measures,
                                                   str(data_dir), return_graph=True)

    _advance("Analizando el uso de las columnas...")
    column_usage = parse_column_usage(tables=tables, relationships=relationships, measures=measures, pages=pages,
                                      output_file=str(data_dir / "column_usage.json"), references=references)

    _advance("Analizando la estructura del modelo...")
    model_structure = parse_model_structure(str(tmdl_dir), tables, relationships, column_usage,
                                            str(data_dir / "model_structure.json"))

    _advance("Leyendo orígenes de datos...")
    datasources = parse_datasources(str(tmdl_dir), str(data_dir / "datasources.json"))

    _advance("Analizando Power Query y modos de almacenamiento...")
    power_query = parse_power_query(str(tmdl_dir), str(data_dir / "power_query.json"))
    storage = parse_storage(tables, relationships, model_structure, power_query, str(data_dir / "storage.json"))

    _advance("Construyendo el linaje de los datos...")
    lineage = parse_lineage(datasources, power_query, storage, tables, reference_graph,
                            str(data_dir / "lineage.json"))

    _advance("Clasificando las tablas...")
    classifications_path = data_dir / "classifications.json"
    analysis = parse_analysis(str(tmdl_dir), str(classifications_path))

    # --- STEP 1a: AI enrichment of ambiguous classifications --------------
    _advance("Revisando con IA las tablas dudosas...")
    enrichment: Dict[str, Any] = {"method": "heuristic_only", "reason": "enrichment module unavailable"}
    if ENRICHMENT_AVAILABLE and analysis:
        try:
            analysis = enrich_classifications(analysis, tables, relationships)
            enrichment = analysis.get("enrichment", enrichment)
            # Re-save so downstream scoring and docs use the result
            with open(classifications_path, "w", encoding="utf-8") as f:
                json.dump(analysis, f, indent=2, ensure_ascii=False)
        except Exception as exc:  # never break the pipeline because of the LLM
            enrichment = {"method": "heuristic_fallback", "error": str(exc)}

    # --- STEP 1b: Post-parse validation -----------------------------------
    validation = validate_parse_results(
        tmdl_dir=tmdl_dir,
        tables=tables,
        relationships=relationships,
        measures=measures,
        pages=pages,
    )

    # --- STEP 2: Scoring --------------------------------------------------
    _advance("Calculando la puntuación...")
    scoring_result = None
    scoring_error: Optional[str] = None
    rules_path = PROJECT_ROOT / "scoring" / "rules.yaml"
    if rules_path.exists():
        try:
            engine = ScoringEngine(str(rules_path))
            scoring_result = engine.score(str(data_dir))
            with open(data_dir / "scoring_result.json", "w", encoding="utf-8") as f:
                json.dump(scoring_result.to_dict(), f, indent=2)
        except Exception as exc:
            scoring_error = f"Scoring failed: {exc}"
    else:
        scoring_error = f"Rules file not found: {rules_path}"

    # --- STEP 3: Visualizations (before docs so the charts can be embedded)
    _advance("Generando gráficos...")
    graph_files: Dict[str, str] = {}
    viz_errors: list[str] = []
    if VISUALIZERS_AVAILABLE:
        t_json = str(data_dir / "tables.json")
        r_json = str(data_dir / "relationships.json")
        m_json = str(data_dir / "measures.json")
        c_json = str(classifications_path)
        u_json = str(data_dir / "column_usage.json")

        viz_tasks = [
            ("relationship_graph", lambda: create_relationship_graph(
                t_json, r_json, str(graphs_dir / "relationship_graph.png"),
                str(graphs_dir / "relationship_graph.html"), classifications_json=c_json)),
            ("measure_dependency", lambda: create_measure_dependency_dag(
                m_json, str(graphs_dir / "measure_dependency.png"), str(graphs_dir / "measure_dependency.html"))),
            ("complexity_heatmap", lambda: create_complexity_heatmap(
                t_json, m_json, c_json, str(graphs_dir / "complexity_heatmap.png"),
                relationships_json=r_json, column_usage_json=u_json)),
            ("schema_distribution", lambda: create_schema_distribution(
                c_json, str(graphs_dir / "schema_distribution.png"), tables_json=t_json)),
            ("datatype_distribution", lambda: create_datatype_distribution(
                t_json, str(graphs_dir / "datatype_distribution.png"))),
        ]
        for name, fn in viz_tasks:
            try:
                fn()
                png = graphs_dir / f"{name}.png"
                if png.exists():
                    graph_files[name] = str(png)
            except Exception as exc:  # one broken chart must not stop the others
                viz_errors.append(f"{name} failed: {exc}")

    # --- STEP 4: Documentation --------------------------------------------
    _advance("Generando la documentación...")
    tech_md = ""
    doc_errors: list[str] = []
    try:
        tech_gen = TechnicalDocumentationGenerator(output_dir=output_dir, pbip_name=project_name)
        tech_md = tech_gen.generate()
        (reports_dir / "TECHNICAL_DOCUMENTATION.md").write_text(tech_md, encoding="utf-8")
    except Exception as exc:
        doc_errors.append(f"Technical documentation failed: {exc}")

    ext_md = ""
    try:
        ext_gen = ExtendedDocumentationGenerator(output_dir=output_dir, pbip_name=project_name)
        ext_md, ext_filename = ext_gen.generate()
        (reports_dir / ext_filename).write_text(ext_md, encoding="utf-8")
    except Exception as exc:
        doc_errors.append(f"Extended documentation failed: {exc}")

    # Compliance report (depends on scoring_result.json existing on disk)
    if (data_dir / "scoring_result.json").exists():
        try:
            comp_gen = ComplianceReportGenerator(
                data_dir=str(data_dir),
                output_dir=str(output_dir),
                pbip_name=project_name,
                rules_path=str(rules_path),
            )
            comp_gen.save()
        except Exception as exc:
            doc_errors.append(f"Compliance report failed: {exc}")

    # --- Collect result ---------------------------------------------------
    return {
        "validation": validation,
        "project_name": project_name,
        "output_dir": output_dir,
        "data_dir": data_dir,
        "reports_dir": reports_dir,
        "graphs_dir": graphs_dir,
        "tables": tables,
        "relationships": relationships,
        "measures": measures,
        "pages": pages,
        "model_structure": model_structure,
        "references": references,
        "datasources": datasources,
        "power_query": power_query,
        "storage": storage,
        "lineage": lineage,
        "enrichment": enrichment,
        "scoring_result": scoring_result,
        "scoring_error": scoring_error,
        "tech_md": tech_md,
        "ext_md": ext_md,
        "graph_files": graph_files,
        "viz_errors": viz_errors,
        "doc_errors": doc_errors,
    }
