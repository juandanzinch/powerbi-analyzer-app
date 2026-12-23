#!/usr/bin/env python3
"""
Master orchestrator for Power BI PBIP analysis and documentation (CLI).

Usage:
    python main.py path/to/OnlineBaseline.pbip
    python main.py ../RecursosFuente/OnlineBaseline.pbip
    python main.py ../RecursosFuente/   (process all projects found)

All discovery and pipeline logic lives in pipeline.py and is shared with
the Streamlit app (app.py) to avoid duplicated implementations.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from pipeline import (
    clean_project_name,
    get_pbip_projects,
    run_pipeline,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Analyze Power BI PBIP projects (.pbip/.SemanticModel) and generate JSON + documentation."
    )
    parser.add_argument(
        "source",
        type=str,
        help="Path to a .pbip folder, a .SemanticModel folder, or a parent folder containing projects",
    )
    return parser.parse_args()


def _cli_progress(fraction: float, message: str) -> None:
    """Progress callback that prints a step message to stdout."""
    print(f"  • [{fraction:.0%}] {message}")


def _print_project_summary(result: dict) -> None:
    """Print counts and warnings collected from a run_pipeline() result."""
    print(f"     Tables:        {len(result['tables'])}")
    print(f"     Relationships: {len(result['relationships'])}")
    print(f"     Measures:      {len(result['measures'])}")
    print(f"     Pages:         {len(result['pages'])}")

    validation = result.get("validation")
    if validation and validation.issues:
        print(f"     Validation:    {validation.critical_count} critical, {validation.warning_count} warning")
        if not validation.is_reliable:
            print("     [WARN] Analysis may be unreliable — review validation issues.")

    scoring_result = result.get("scoring_result")
    if scoring_result:
        print(f"     Score:         {scoring_result.global_score}/100 (Grade: {scoring_result.grade})")
        print(f"     Issues:        {scoring_result.critical_count} CRITICAL, {scoring_result.warning_count} WARNING, {scoring_result.info_count} INFO")
    elif result.get("scoring_error"):
        print(f"     [WARN] {result['scoring_error']}")

    for err in result.get("doc_errors", []):
        print(f"     [WARN] {err}")

    graph_files = result.get("graph_files", {})
    print(f"     Charts:        {len(graph_files)} generated")
    for err in result.get("viz_errors", []):
        print(f"     [WARN] {err}")

    print(f"     Output:        {result['output_dir']}")


def main() -> None:
    args = parse_args()
    source_path = Path(args.source).resolve()

    if not source_path.exists():
        print(f"[ERROR] Path not found: {source_path}")
        raise SystemExit(1)

    pbip_projects = get_pbip_projects(source_path)

    if not pbip_projects:
        print(f"[ERROR] No projects found in: {source_path}")
        print("")
        print("Expected folder structure (example):")
        print("  RecursosFuente/")
        print("  ├── MyProject.SemanticModel/")
        print("  │   └── definition/  (TMDL files) ← Required")
        print("  ├── MyProject.Report/")
        print("  ├── AnotherProject.SemanticModel/")
        print("  └── AnotherProject.Report/")
        print("")
        print("Or extracted folder:")
        print("  Project.pbip/ containing *.SemanticModel/ and *.Report/")
        raise SystemExit(1)

    print(f"Found {len(pbip_projects)} project(s) to process\n")

    output_base_dir = Path.cwd() / "reports"
    output_base_dir.mkdir(exist_ok=True)

    total_processed = 0
    total_skipped = 0

    for idx, project_root in enumerate(pbip_projects, 1):
        project_name = clean_project_name(project_root)

        print("=" * 80)
        print(f"[{idx}/{len(pbip_projects)}] Processing: {project_root.name}")
        print("=" * 80)

        try:
            result = run_pipeline(
                project_root,
                output_base_dir,
                progress_cb=_cli_progress,
            )
        except FileNotFoundError as exc:
            print(f"[WARN] {exc}")
            print("       Skipping this project...\n")
            total_skipped += 1
            continue

        print(f"\n[DONE] {project_name}")
        _print_project_summary(result)
        print()

        total_processed += 1

    # -------------------------
    # Final summary
    # -------------------------
    print("\n" + "=" * 80)
    print("[BATCH PROCESSING SUMMARY]")
    print("=" * 80)
    print(f"Total processed: {total_processed}")
    print(f"Total skipped: {total_skipped}")
    print(f"Output base directory: {output_base_dir}\n")

    if total_processed > 0:
        print("Generated files per project:")
        print("  [DIR] data/")
        print("     |-- tables.json")
        print("     |-- relationships.json")
        print("     |-- measures.json")
        print("     |-- pages.json")
        print("     |-- datasources.json")
        print("     |-- power_query.json")
        print("     |-- storage.json")
        print("     |-- lineage.json")
        print("     |-- classifications.json")
        print("     |-- column_usage.json")
        print("     |-- references.json")
        print("     |-- model_structure.json")
        print("     |-- unused_measures.json")
        print("     `-- scoring_result.json\n")
        print("  [DIR] reports/")
        print("     |-- compliance_report.md")
        print("     |-- TECHNICAL_DOCUMENTATION.md")
        print("     `-- powerbi_analysis_*.md\n")
        print("  [DIR] graphs/")
        print("     |-- relationship_graph.png / .html")
        print("     |-- measure_dependency.png / .html")
        print("     |-- schema_distribution.png")
        print("     |-- complexity_heatmap.png")
        print("     `-- datatype_distribution.png\n")
    print("=" * 80)


if __name__ == "__main__":
    main()
