#!/usr/bin/env python3
"""
Documentación automática de modelos semánticos de Power BI — Streamlit

Ephemeral analysis: upload ZIP → analyse → preview the model → download the docs → cleanup.
No persistent storage. Handles projects from ~100 KB to ~3.3 GB.
"""

from __future__ import annotations

import atexit
import io
import json
import re
import shutil
import tempfile
import time
import zipfile
from collections import Counter
from pathlib import Path
from typing import List, Set

import streamlit as st
import streamlit.components.v1 as components

from pipeline import (
    clean_project_name,
    get_pbip_projects,
    run_pipeline,
)
from insights import executive_report
from insights.indicators import build_indicators
from report.base_documentation_generator import BaseDocumentationGenerator

# Small sales project bundled with the app for "Probar con el ejemplo"
_SAMPLE_DIR = Path(__file__).resolve().parent / "sample"
_PIPELINE_STEPS = 15  # number of _advance() calls in pipeline.run_pipeline


# ============================================================================
# Security: zip-bomb protection
# ============================================================================

# Max total decompressed size: 10 GB (generous for a ~3.3 GB ZIP)
_MAX_DECOMPRESSED_BYTES = 10 * 1024 * 1024 * 1024
# Max compression ratio per entry (decompressed / compressed)
_MAX_COMPRESSION_RATIO = 200
# Forbidden extensions inside the ZIP (nested archives, executables)
_BLOCKED_EXTENSIONS: Set[str] = {
    ".zip", ".gz", ".tar", ".7z", ".rar", ".exe", ".dll", ".bat", ".cmd",
    ".sh", ".msi", ".ps1",
}


class ZipBombError(Exception):
    """Raised when the uploaded ZIP looks like a zip-bomb."""


def _validate_zip_safety(zf: zipfile.ZipFile) -> None:
    """
    Inspect every entry in the ZIP *before* extracting.

    Raises ZipBombError if:
    - total decompressed size exceeds _MAX_DECOMPRESSED_BYTES
    - any single entry's compression ratio exceeds _MAX_COMPRESSION_RATIO
    - the archive contains nested ZIPs or blocked file types
    """
    total_uncompressed = 0

    for info in zf.infolist():
        # Skip directories
        if info.is_dir():
            continue

        # --- blocked extensions ---
        ext = Path(info.filename).suffix.lower()
        if ext in _BLOCKED_EXTENSIONS:
            raise ZipBombError(
                f"Blocked file type found inside ZIP: {info.filename} ({ext}). "
                f"Remove it and try again."
            )

        # --- per-entry ratio ---
        compressed = info.compress_size or 1  # avoid division by zero
        ratio = info.file_size / compressed
        if ratio > _MAX_COMPRESSION_RATIO:
            raise ZipBombError(
                f"Suspicious compression ratio ({ratio:.0f}:1) on "
                f"{info.filename}. Upload rejected for safety."
            )

        # --- cumulative size ---
        total_uncompressed += info.file_size
        if total_uncompressed > _MAX_DECOMPRESSED_BYTES:
            raise ZipBombError(
                f"Total decompressed size exceeds "
                f"{_MAX_DECOMPRESSED_BYTES / (1024**3):.0f} GB limit. "
                f"Upload rejected."
            )


# ============================================================================
# Selective extraction (large-file optimisation)
# ============================================================================

# Only these extensions / path fragments are needed by the parsers.
_REQUIRED_EXTENSIONS: Set[str] = {".tmdl", ".json", ".tmd", ".pbip"}
_REQUIRED_PATH_FRAGMENTS = {
    "definition", "semanticmodel", "report", "tables", "pages",
    "cultures", "roles", "expressions",
}


def _should_extract(entry_name: str) -> bool:
    """
    Return True if *entry_name* is needed for analysis.

    Skips images, fonts, themes, static assets, and any other
    non-essential content that inflates large Power BI exports.
    """
    lower = entry_name.lower()
    ext = Path(lower).suffix

    # Always keep directories (they are cheap and needed for structure)
    if entry_name.endswith("/"):
        return True

    # Always keep essential extensions
    if ext in _REQUIRED_EXTENSIONS:
        return True

    # Keep files whose path contains known required fragments
    parts = set(lower.replace("\\", "/").split("/"))
    if parts & _REQUIRED_PATH_FRAGMENTS:
        # Within required directories, keep .json and .tmdl (already
        # covered above) plus anything that might be a definition file.
        return True

    # Skip everything else (images, fonts, themes, staticResources, etc.)
    return False


def _selective_extract(zf: zipfile.ZipFile, dest: Path) -> int:
    """
    Extract only analysis-relevant entries from *zf* into *dest*.

    Returns the number of entries extracted.
    """
    extracted = 0
    for info in zf.infolist():
        if not _should_extract(info.filename):
            continue
        zf.extract(info, dest)
        extracted += 1
    return extracted


# ============================================================================
# Temp-dir lifecycle management
# ============================================================================

_ACTIVE_TMPDIRS: List[str] = []


def _register_tmpdir(path: str) -> None:
    """Track a temp directory so it can be cleaned up on exit."""
    _ACTIVE_TMPDIRS.append(path)


def _cleanup_all_tmpdirs() -> None:
    """Remove every tracked temp directory (best-effort)."""
    while _ACTIVE_TMPDIRS:
        d = _ACTIVE_TMPDIRS.pop()
        shutil.rmtree(d, ignore_errors=True)


# Register atexit so orphaned tempdirs are cleaned even on crashes.
atexit.register(_cleanup_all_tmpdirs)


# ============================================================================
# Streamlit UI
# ============================================================================

def main():
    st.set_page_config(
        page_title="Documentación de modelos Power BI",
        page_icon="📊",
        layout="wide",
    )

    # ------ Header --------------------------------------------------------
    st.title("📊 Documentación de modelos semánticos Power BI")
    st.markdown(
        "Lee tu proyecto `.pbip` y muestra una vista previa detallada del modelo semántico, "
        "lista para documentar."
    )

    # ------ Sidebar: Upload -----------------------------------------------
    with st.sidebar:
        st.header("Subir proyecto")
        uploaded = st.file_uploader(
            "Elige un archivo ZIP con tu proyecto de Power BI",
            type=["zip"],
            help="Admite proyectos desde ~100 KB hasta ~3,3 GB.",
        )
        analyse_btn = st.button("🚀 Analizar", disabled=uploaded is None, width="stretch", type="primary")
        sample_btn = st.button("🧪 Probar con el ejemplo", width="stretch", key="sample_sidebar",
                               help="Analiza un pequeño proyecto de ventas incluido en la app, sin subir nada.")

    # ------ Main area -----------------------------------------------------
    if analyse_btn and uploaded is not None:
        _run_analysis(uploaded=uploaded)
    elif sample_btn:
        _run_analysis(sample_dir=_SAMPLE_DIR)

    if st.session_state.get("results"):
        _render_results(st.session_state["results"])
        return

    # ------ First steps ---------------------------------------------------
    if uploaded is not None:
        st.info("Archivo listo. Pulsa **🚀 Analizar** en la barra lateral para empezar.")
    if _render_welcome():
        _run_analysis(sample_dir=_SAMPLE_DIR)
        if st.session_state.get("results"):
            st.rerun()


# ============================================================================
# Analysis runner
# ============================================================================

class _Progress:
    """Step-by-step progress: a bar with the current step plus the list of finished steps.

    Same ``progress(frac, text=...)`` call as ``st.progress`` so the runner code stays unchanged.
    """

    def __init__(self, label: str):
        self.t0 = time.time()
        self.status = st.status(f"⏳ {label}", expanded=True)
        with self.status:
            st.caption("Un proyecto mediano suele tardar entre unos segundos y un par de minutos. "
                       "Aquí ves cada paso a medida que termina.")
            self.bar = st.progress(0.0, text="Empezando…")
            self.log = st.empty()
        self.done: list[str] = []
        self.current = ""

    def _secs(self) -> int:
        return int(time.time() - self.t0)

    def progress(self, frac: float, text: str = "") -> None:
        text = (text or "").strip()
        if text and text != self.current:
            if self.current:
                self.done.append(self.current.rstrip(".…"))
            self.current = text
        frac = max(0.0, min(float(frac), 1.0))
        self.bar.progress(frac, text=f"{self.current}  ·  {int(frac * 100)} %  ·  {self._secs()} s")
        lines = [f"✅ {d}" for d in self.done[-8:]]
        if len(self.done) > 8:
            lines.insert(0, f"… {len(self.done) - 8} pasos anteriores")
        if self.current:
            lines.append(f"⏳ **{self.current}**")
        self.log.markdown("  \n".join(lines))

    def finish(self, ok: bool) -> None:
        if ok:
            if self.current:
                self.done.append(self.current.rstrip(".…"))
                self.current = ""
            self.log.markdown("  \n".join([f"✅ {d}" for d in self.done[-8:]]))
            self.bar.progress(1.0, text=f"¡Listo! · {self._secs()} s")
            self.status.update(label=f"✅ Análisis terminado en {self._secs()} s", state="complete",
                               expanded=False)
        else:
            self.status.update(label="❌ El análisis no se ha completado: revisa el mensaje de abajo",
                               state="error", expanded=True)


def _run_analysis(uploaded=None, sample_dir: Path | None = None):
    """Unzip the upload (or copy the bundled sample), run the pipeline, store results in session_state."""
    # --- Clean up previous run's tempdir and results ----------------------
    prev_tmpdir = st.session_state.pop("_tmpdir", None)
    if prev_tmpdir:
        shutil.rmtree(prev_tmpdir, ignore_errors=True)
    # A failed run must not keep showing the previous project's results (their files are gone)
    st.session_state.pop("results", None)

    tmpdir = tempfile.mkdtemp(prefix="pbip_")
    _register_tmpdir(tmpdir)
    tmpdir_path = Path(tmpdir)
    is_sample = sample_dir is not None
    progress = _Progress("Analizando el proyecto de ejemplo…" if is_sample else "Analizando tu proyecto…")

    try:
        extract_dir = tmpdir_path / "input"
        if is_sample:
            progress.progress(0.05, text="Preparando el proyecto de ejemplo...")
            if not Path(sample_dir).is_dir():
                st.error("El proyecto de ejemplo no está disponible en esta instalación.")
                return
            shutil.copytree(sample_dir, extract_dir)
        else:
            progress.progress(0.0, text="Guardando el archivo...")

            # --- Stream upload to disk (avoids loading into RAM) ----------
            zip_path = tmpdir_path / "upload.zip"
            with open(zip_path, "wb") as f:
                shutil.copyfileobj(uploaded, f, 8 * 1024 * 1024)
            uploaded.seek(0)

            progress.progress(0.03, text="Comprobando que el ZIP es seguro...")

            # --- Zip-bomb & safety checks ---------------------------------
            try:
                with zipfile.ZipFile(zip_path, "r") as zf:
                    _validate_zip_safety(zf)
            except ZipBombError as bomb_err:
                st.error(f"Archivo rechazado: {bomb_err}")
                return

            progress.progress(0.05, text="Extrayendo solo los archivos del modelo y del informe...")

            # --- Selective extraction -------------------------------------
            extract_dir.mkdir()
            with zipfile.ZipFile(zip_path, "r") as zf:
                total_entries = len(zf.infolist())
                extracted = _selective_extract(zf, extract_dir)

            # Free disk: remove uploaded ZIP immediately
            zip_path.unlink(missing_ok=True)

            skipped = total_entries - extracted
            if skipped > 0:
                st.caption(
                    f"Extraídos {extracted}/{total_entries} archivos "
                    f"({skipped} no necesarios omitidos)."
                )

        progress.progress(0.10, text="Buscando proyectos de Power BI...")

        # --- Discover projects --------------------------------------------
        projects = get_pbip_projects(extract_dir)

        # Search one level deeper (zip root > folder > .SemanticModel)
        if not projects:
            for child in extract_dir.iterdir():
                if child.is_dir():
                    projects = get_pbip_projects(child)
                    if projects:
                        break

        if not projects:
            st.error(
                "No se ha encontrado ningún proyecto de Power BI en el ZIP. "
                "Comprueba que contiene una carpeta `.SemanticModel/definition/` "
                "con archivos `.tmdl`."
            )
            return

        # --- Run pipeline per project -------------------------------------
        output_base = tmpdir_path / "reports"
        output_base.mkdir()

        all_results: list[dict] = []
        for idx, proj in enumerate(projects):
            pname = clean_project_name(proj)
            progress.progress(
                0.10 + 0.85 * (idx / len(projects)),
                text=f"Analizando el proyecto {idx + 1}/{len(projects)}: {pname}",
            )

            def _prog(
                frac, msg,
                _base=0.10 + 0.85 * (idx / len(projects)),
                _span=0.85 / len(projects),
            ):
                step = max(1, min(_PIPELINE_STEPS, round(frac * _PIPELINE_STEPS)))
                where = f"{pname} · " if len(projects) > 1 else ""
                progress.progress(min(_base + _span * frac, 0.99),
                                  text=f"{where}Paso {step} de {_PIPELINE_STEPS}: {msg}")

            try:
                result = run_pipeline(proj, output_base, progress_cb=_prog)
                all_results.append(result)
            except Exception as exc:
                st.warning(f"Se ha omitido **{pname}**: {exc}")

        progress.progress(0.97, text="Preparando la vista previa...")

        if not all_results:
            st.error("Se han omitido todos los proyectos: revisa los avisos de arriba.")
            return

        for r in all_results:
            r["is_sample"] = is_sample

        # Clean up extracted input to free disk
        shutil.rmtree(extract_dir, ignore_errors=True)

        st.session_state["results"] = all_results
        st.session_state["_tmpdir"] = tmpdir

    except zipfile.BadZipFile:
        st.error("El archivo subido no es un ZIP válido.")
    except Exception as exc:
        st.error(f"Error inesperado: {exc}")
    finally:
        # Guarantee cleanup on ANY failure path.  On success the tmpdir
        # stays alive (held by session_state) until the next run or
        # session end / atexit.
        ok = bool(st.session_state.get("results"))
        progress.finish(ok)
        if not ok:
            shutil.rmtree(tmpdir, ignore_errors=True)


# ============================================================================
# Render results: one page, one section per part of the semantic model
# ============================================================================

def _render_results(all_results: list[dict]):
    """Single preview page of the semantic model (no tabs)."""
    if len(all_results) > 1:
        names = [r["project_name"] for r in all_results]
        selected = st.selectbox("Elige el proyecto", names)
        result = next(r for r in all_results if r["project_name"] == selected)
    else:
        result = all_results[0]

    if result.get("is_sample"):
        st.info("🧪 Estás viendo el **proyecto de ejemplo** (un pequeño modelo de ventas con algunos problemas "
                "puestos a propósito). Para documentar el tuyo, sube un ZIP en la barra lateral.")

    st.subheader(f"Proyecto: {result['project_name']}")
    _section("Resumen", _section_summary, result)
    _section("Origen de los datos", _section_origin, result)
    _section("Tablas", _section_tables, result)
    _section("Relaciones", _section_relationships, result)
    _section("Medidas", _section_measures, result)
    _section("Uso y dependencias", _section_usage, result)
    _section("Estructura del modelo", _section_model_structure, result)
    _section("Cumplimiento", _section_compliance, result)
    _section("Documentación", _section_documentation, result)


def _section(title: str, fn, r: dict) -> None:
    """Render one section; a bug there must never hide the rest of the preview."""
    st.divider()
    st.header(title)
    try:
        fn(r)
    except Exception as exc:
        st.warning(f"«{title}» no se ha podido mostrar: {exc}. El resto de secciones sigue disponible.")


# ---- Resumen -------------------------------------------------------------

def _section_summary(r: dict):
    sr = r.get("scoring_result")
    if sr is not None:
        light = executive_report.light_for_score(sr.global_score)
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric(f"{executive_report.LIGHT_EMOJI[light]} Puntuación", f"{sr.global_score}/100")
        c2.metric("Nota", sr.grade)
        c3.metric("Críticos", sr.critical_count)
        c4.metric("Avisos", sr.warning_count)
        c5.metric("Informativos", sr.info_count)

        dims = st.columns(len(executive_report.AREAS))
        for col, (label, key) in zip(dims, executive_report.AREAS):
            dim_score = getattr((sr.dimensions or {}).get(key), "score", None)
            dim_light = executive_report.light_for_score(dim_score)
            col.metric(f"{executive_report.LIGHT_EMOJI[dim_light]} {label}",
                       f"{dim_score}/100" if dim_score is not None else "—")
    else:
        st.warning(f"La puntuación no se ha podido calcular: {r.get('scoring_error') or 'sin detalle'}")

    validation = r.get("validation")
    if validation and validation.issues:
        if not validation.is_reliable:
            st.error(
                "El análisis puede ser **poco fiable** por problemas al leer archivos. "
                "Revisa los avisos antes de confiar en la puntuación."
            )
        with st.expander(f"Avisos de lectura de los archivos ({len(validation.issues)})"):
            for vi in validation.issues:
                icon = {"CRITICAL": "\U0001f534", "WARNING": "\u26a0\ufe0f"}.get(vi.severity, "\u2139\ufe0f")
                st.markdown(f"{icon} **[{vi.code}]** {vi.message}")

    _render_enrichment_note(r.get("enrichment") or {})

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Tablas", len(r.get("tables", [])))
    c2.metric("Relaciones", len(r.get("relationships", [])))
    c3.metric("Medidas", len(r.get("measures", [])))
    c4.metric("Páginas", len(r.get("pages", [])))

    indicators = build_indicators(r)
    if indicators:
        st.subheader("Indicadores clave")
        st.dataframe([{
            "Indicador": i["label"],
            "Cumplen": f"{i['part']} de {i['total']}",
            "%": i["pct"],
            "Estado": executive_report.LIGHT_EMOJI[i["light"]],
            "Qué mide": i["help"],
        } for i in indicators], width="stretch", hide_index=True)


def _render_enrichment_note(enrichment: dict):
    """Short note on how table roles were classified (AI or rules)."""
    method = enrichment.get("method")
    if method == "ai_enhanced":
        n = enrichment.get("tables_enriched", 0)
        attempted = enrichment.get("tables_attempted", n)
        model = enrichment.get("model_used", "")
        role = enrichment.get("model_role", "")
        threshold = enrichment.get("threshold")
        msg = f"\U0001f916 {n}/{attempted} tabla(s) dudosa(s) clasificada(s) con IA \u2014 modelo: `{model}`"
        if role and role != "all":
            msg += f" ({role})"
        if threshold is not None:
            msg += f" \u2014 tablas con confianza de las reglas por debajo del {threshold:.0%}"
        st.caption(msg)
    elif method == "heuristic_sufficient":
        threshold = enrichment.get("threshold")
        st.caption(f"\U0001f4d0 Todas las tablas se han clasificado por reglas con confianza \u2265 {threshold:.0%}; "
                   "no ha hecho falta la IA.")
    elif method == "heuristic_fallback":
        st.caption(f"\u26a0\ufe0f La clasificaci\u00f3n con IA ha fallado: se usan las reglas. "
                   f"Error: {enrichment.get('error', 'desconocido')}")


# ---- Origen de los datos -------------------------------------------------

def _section_origin(r: dict):
    lin = r.get("lineage") or {}
    if not lin:
        st.info("Análisis de linaje no disponible. Vuelve a ejecutar el análisis.")
    else:
        st.caption(
            "Linaje estructural a partir del código M, las particiones, el DAX y los archivos del informe: "
            "sistema de origen > objeto de origen > consulta de Power Query > tabla > columna > medida > visual. "
            "No se conecta a los orígenes. Cada enlace tiene una confianza: declarada (archivos del modelo e "
            "informe), analizada (texto M o SQL) o inferida (coincidencia de nombres de columna)."
        )
        s = lin.get("summary", {}) or {}
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Sistemas de origen", s.get("source_systems", 0))
        c2.metric("Objetos de origen", s.get("source_objects", 0),
                  help=f"{s.get('source_objects_used_in_report', 0)} llegan a un visual, página o marcador")
        c3.metric("Tablas con origen", f"{s.get('tables_with_source', 0)} / {len(lin.get('tables', []))}")
        c4.metric("Columnas enlazadas a una columna de origen",
                  f"{s.get('data_columns_with_source_column', 0)} / {s.get('data_columns', 0)}",
                  help="Solo fuentes de base de datos; coincidencia por nombre de columna (inferida).")

        pq = r.get("power_query") or {}
        st.subheader("Parámetros")
        params = pq.get("parameters", []) or []
        if params:
            st.dataframe([{"Parameter": p["name"], "Type": p.get("type"), "Current value": str(p.get("value")),
                           "Used by": ", ".join(p.get("used_by", []) or []) or "Not used by any query"}
                          for p in params], width="stretch", hide_index=True)
        else:
            st.caption("No Power Query parameters.")

        st.subheader("Objetos de origen y su impacto en el informe")
        st.dataframe([{"Source object": x["object"], "System": x["system"], "Type": x.get("source_type"),
                       "Queries": ", ".join(x.get("queries", [])), "Tables": ", ".join(x.get("tables", [])),
                       "Measures": x.get("measures", 0), "Visuals": x.get("visuals", 0),
                       "Pages": ", ".join(x.get("pages", [])), "Reaches report": x.get("used_in_report")}
                      for x in lin.get("sources", [])], width="stretch", hide_index=True)

        st.subheader("Tablas y su origen")
        st.dataframe([{"Table": t["table"], "Storage mode": t.get("storage_mode"),
                       "Source objects": ", ".join(t.get("source_objects", [])),
                       "Queries": ", ".join(t.get("queries", [])), "Parameters": ", ".join(t.get("parameters", [])),
                       "From tables (DAX)": ", ".join(t.get("upstream_tables", [])),
                       "Visuals": t.get("visuals", 0), "Pages": len(t.get("pages", []))}
                      for t in lin.get("tables", [])], width="stretch", hide_index=True)

        with st.expander("Limitaciones del linaje"):
            st.markdown("\n".join(f"- {item}" for item in lin.get("limitations", []) or []))

    with st.expander("Power Query"):
        _power_query_detail(r.get("power_query") or {})
    with st.expander("Modos de almacenamiento"):
        _storage_detail(r.get("storage") or {})


def _power_query_detail(pq: dict):
    if not pq:
        st.info("Análisis de Power Query no disponible.")
        return
    ps = pq.get("summary", {}) or {}
    roles = pq.get("role_labels", {}) or {}
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Queries", ps.get("queries", 0))
    c2.metric("Applied steps", ps.get("total_steps", 0), help=f"Max {ps.get('max_steps', 0)} in one query")
    c3.metric("Foldable queries", ps.get("foldable_queries", 0),
              help="Queries reading a source that supports query folding (databases).")
    c4.metric("With folding risks", ps.get("queries_with_folding_risks", 0))
    findings = pq.get("findings", []) or []
    catalog = pq.get("finding_catalog", {}) or {}
    st.subheader(f"Findings ({len(findings)})")
    st.dataframe([{"Code": f["code"], "Finding": f["name"], "Severity": f["severity"], "Query": f["query"],
                   "Step": f.get("step") or "", "Detail": f["detail"],
                   "How to fix": catalog.get(f["code"], {}).get("fix", "")} for f in findings],
                 width="stretch", hide_index=True)
    st.subheader("Queries")
    queries = pq.get("queries", []) or []
    st.dataframe([{"Query": q["id"], "Role": roles.get(q["role"], q["role"]), "Group": q.get("query_group"),
                   "Sources": ", ".join(q.get("source_types", [])), "Steps": q.get("step_count", 0),
                   "Foldable source": q.get("foldable"), "References": ", ".join(q.get("references", [])),
                   "Referenced by": ", ".join(q.get("referenced_by", [])),
                   "Parameters": ", ".join(q.get("parameters_used", []))} for q in queries],
                 width="stretch", hide_index=True)
    with_steps = [q for q in queries if q.get("steps")]
    if with_steps:
        chosen = st.selectbox("Applied steps of", with_steps, format_func=lambda q: q["id"], key="pq_q")
        st.dataframe([{"#": i + 1, "Step": s_["name"], "Main function": s_.get("operation", ""),
                       "Functions": ", ".join(s_.get("functions", []))}
                      for i, s_ in enumerate(chosen["steps"])], width="stretch", hide_index=True)
        if chosen.get("column_origins"):
            st.caption("Columns renamed, added or expanded in this query")
            st.dataframe([{"Column": c, "Origin": o.get("kind"), "From columns": ", ".join(o.get("from", [])),
                           "From query": o.get("query") or ", ".join(o.get("queries", []) or [])}
                          for c, o in chosen["column_origins"].items()],
                         width="stretch", hide_index=True)


def _storage_detail(stg: dict):
    if not stg:
        st.info("Análisis de almacenamiento no disponible.")
        return
    ss = stg.get("summary", {}) or {}
    labels = stg.get("mode_labels", {}) or {}
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Default mode", labels.get(ss.get("default_mode"), ss.get("default_mode")))
    c2.metric("Composite model", "Yes" if ss.get("is_composite") else "No")
    c3.metric("Aggregation tables", len(ss.get("aggregation_tables", [])))
    c4.metric("Incremental refresh tables", len(ss.get("incremental_refresh_tables", [])))
    findings = stg.get("findings", []) or []
    if findings:
        st.dataframe([{"Code": f["code"], "Finding": f["name"], "Severity": f["severity"],
                       "Table": f.get("table") or "-", "Detail": f["detail"], "How to fix": f["fix"]}
                      for f in findings], width="stretch", hide_index=True)
    st.dataframe([{"Table": t["table"], "Storage mode": labels.get(t["storage_mode"], t["storage_mode"]),
                   "Partitions": ", ".join(f"{p['name']} ({p['kind']}, {labels.get(p['storage_mode'], p['storage_mode'])})"
                                           for p in t["partitions"]),
                   "Sources": ", ".join(t.get("source_types", [])),
                   "Aggregation of": ", ".join((t.get("aggregation") or {}).get("base_tables", [])),
                   "Incremental refresh": "Yes" if t["incremental_refresh"]["configured"] else "No"}
                  for t in stg.get("tables", [])], width="stretch", hide_index=True)


# ---- Tablas --------------------------------------------------------------

_TABLE_KIND_LABELS = {
    "MODEL_TABLE": "Source query (M)",
    "CALCULATED_TABLE": "Calculated table (DAX)",
    "CALCULATION": "Measure table",
    "CALCULATION_GROUP": "Calculation group",
    "FIELD_PARAMETER": "Field parameter",
    "PARAMETER": "What-if parameter",
    "AUTO_DATE": "Auto date/time table",
    "UNKNOWN": "Unknown",
}


def _section_tables(r: dict):
    tables = r.get("tables", [])
    if not tables:
        st.info("No tables found.")
        return

    # Load classifications if available
    cls_path = r["data_dir"] / "classifications.json"
    cls_map = {}
    if cls_path.exists():
        with open(cls_path, encoding="utf-8") as f:
            cls_data = json.load(f)
        for tc in cls_data.get("table_classifications", []):
            cls_map[tc.get("table_name") or tc.get("name", "")] = tc

    column_status: dict[str, Counter] = {}
    for c in (r.get("references") or {}).get("columns", []):
        column_status.setdefault(c["table"], Counter())[c["status"]] += 1

    rows = []
    for t in tables:
        name = t.get("name", "")
        cls = cls_map.get(name, {})
        status = column_status.get(name, Counter())
        rows.append({
            "Table": name,
            "Role (inferred)": cls.get("classification", "—"),
            "Confidence": f"{cls.get('confidence', 0):.0%}" if cls.get("confidence") else "—",
            "Classified by": ("\U0001f916 AI" if cls.get("classification_method") == "ai" else "\U0001f4d0 Rules") if cls else "—",
            "AI reasoning": cls.get("ai_reasoning", "") if cls.get("classification_method") == "ai" else "",
            "Definition": _TABLE_KIND_LABELS.get(t.get("table_kind", ""), t.get("table_kind", "—")),
            "Columns": t.get("column_count", 0),
            "Calculated columns": t.get("calculated_column_count", 0),
            "Hidden columns": t.get("hidden_column_count", 0),
            "Columns used in report": status.get("REPORT", 0) + status.get("INDIRECT", 0),
            "Columns model-only": status.get("MODEL_ONLY", 0),
            "Columns unused": status.get("UNUSED", 0),
            "Measures": t.get("measure_count", 0),
            "Hierarchies": t.get("hierarchy_count", 0),
            "Description": t.get("description") or "",
        })

    hide_auto = st.checkbox("Hide auto date/time tables (LocalDateTable_*)", value=True)
    if hide_auto:
        rows = [row for row, t in zip(rows, tables) if not t.get("is_auto_date")]
    st.dataframe(rows, width="stretch", hide_index=True)
    st.caption(
        "**Role (inferred)** is a heuristic classification (fact, dimension…); tables below the confidence "
        "threshold may be reclassified by AI — see **Classified by** and **AI reasoning**. "
        "**Definition** is how the table is declared in TMDL (partition source, calculation group, field parameter). "
        "Column usage comes from the **Uso y dependencias** section (direct report use + use through measures)."
    )


# ---- Relaciones ----------------------------------------------------------

def _section_relationships(r: dict):
    rels = r.get("relationships", [])
    if not rels:
        st.info("No relationships found.")
        return

    rows = []
    for rel in rels:
        rows.append({
            "From": rel.get("from_table", ""),
            "Column (from)": rel.get("from_column", ""),
            "To": rel.get("to_table", ""),
            "Column (to)": rel.get("to_column", ""),
            "Cardinality": rel.get("cardinality", ""),
            "Active": "Yes" if rel.get("is_active", True) else "No",
        })
    st.dataframe(rows, width="stretch", hide_index=True)


# ---- Medidas -------------------------------------------------------------

def _section_measures(r: dict):
    measures = r.get("measures", [])
    if not measures:
        st.info("No measures found.")
        return

    rows = []
    for m in measures:
        rows.append({
            "Measure": m.get("name", ""),
            "Table": m.get("table", ""),
            "Usage status": m.get("usage_status", ""),
            "Role": m.get("architectural_role", ""),
            "Complexity": m.get("complexity_score", ""),
            "Referenced by": m.get("dependents_count", 0),
            "References": len(m.get("dependencies") or []),
            "Visuals affected": (m.get("blast_radius") or {}).get("visuals", 0),
            "Format string": "Dynamic" if m.get("has_dynamic_format_string") else "Yes" if m.get("has_format") else "No",
        })
    st.dataframe(rows, width="stretch", hide_index=True)
    st.caption("**Usage status** and **Visuals affected** are explained in the **Uso y dependencias** section.")


# ---- Uso y dependencias --------------------------------------------------

_CONSUMER_LABELS = {
    "measure": "Measure (DAX)", "calculated_column": "Calculated column (DAX)",
    "calculated_table": "Calculated table (DAX)", "field_parameter": "Field parameter",
    "calculation_item": "Calculation item", "rls_filter": "Security role filter (RLS)",
    "dynamic_format_string": "Dynamic format string", "relationship": "Relationship key",
    "sort_by_column": "Sort by column", "group_by": "Group by column", "hierarchy_level": "Hierarchy level",
    "visual_field": "Visual field", "slicer": "Slicer", "visual_filter": "Visual-level filter",
    "page_filter": "Page-level filter", "report_filter": "Report-level filter",
    "tooltip_filter": "Tooltip page filter", "drillthrough_filter": "Drillthrough filter",
    "conditional_formatting": "Conditional formatting", "visual_sort": "Visual sort", "bookmark": "Bookmark",
    "mobile_layout": "Mobile layout", "visual_state": "Visual expand/collapse state",
    "format_selector": "Formatting selector (not usage)",
}


def _section_usage(r: dict):
    ref = r.get("references") or {}
    if not ref:
        st.info("Reference analysis not available.")
        return

    st.caption(
        "Structural analysis: DAX expressions are parsed with a DAX tokenizer (comments, strings and variables "
        "are handled), and the report definition files are read to find every visual, filter, bookmark and "
        "formatting rule that uses a field. It shows where objects are referenced, not query performance."
    )
    summary = ref.get("summary", {}) or {}
    labels = ref.get("status_labels", {}) or {}
    ms, cs = summary.get("measures_by_status", {}) or {}, summary.get("columns_by_status", {}) or {}

    st.dataframe([{"Status": s, "Meaning": meaning, "Measures": ms.get(s, 0), "Columns": cs.get(s, 0)}
                  for s, meaning in labels.items()], width="stretch", hide_index=True)

    g = ref.get("graph_metrics", {}) or {}
    c1, c2, c3 = st.columns(3)
    c1.metric("Longest measure chain", g.get("max_chain_depth", 0), help=" > ".join(g.get("longest_chain", [])))
    c2.metric("Circular references", g.get("cycle_count", 0))
    c3.metric("Unresolved DAX references", summary.get("unresolved_dax_references", 0))

    # Object explorer
    st.subheader("Object explorer")
    kind = st.radio("Object type", ["Measures", "Columns"], horizontal=True, key="ref_kind")
    objects = ref.get("measures", []) if kind == "Measures" else ref.get("columns", [])
    statuses = st.multiselect("Usage status", list(labels), default=list(labels), key="ref_status")
    objects = [o for o in objects if o.get("status") in statuses]
    label = (lambda o: f"[{o['name']}]  — {o['table']}") if kind == "Measures" else \
        (lambda o: f"{o['table']}[{o['column']}]")
    st.dataframe([{
        "Object": label(o), "Status": o.get("status"),
        "Direct report uses": o.get("report_consumer_count", 0),
        "Visuals affected": (o.get("blast_radius") or {}).get("visuals", 0),
        "Pages affected": (o.get("blast_radius") or {}).get("pages", 0),
        "Measures affected": (o.get("blast_radius") or {}).get("measures", 0),
        "Used as": ", ".join(f"{_CONSUMER_LABELS.get(k, k)} ({v})" for k, v in (o.get("consumers_by_type") or {}).items()),
    } for o in objects], width="stretch", hide_index=True)

    if objects:
        chosen = st.selectbox("Show consumers of", objects, format_func=label, key="ref_obj")
        consumers = chosen.get("consumers", []) or []
        st.caption(f"{len(consumers)} consumers. 'DAX context' tells how the object is used inside the expression "
                   "(filter argument, iterator, aggregation, USERELATIONSHIP...).")
        st.dataframe([{
            "Consumer type": _CONSUMER_LABELS.get(c.get("consumer_type"), c.get("consumer_type")),
            "Consumer": c.get("consumer", ""),
            "DAX context": ", ".join(c.get("contexts", []) or []),
            "Page": c.get("page", ""), "Role": c.get("role", ""),
        } for c in consumers], width="stretch", hide_index=True)

    cycles = g.get("cycles") or []
    if cycles:
        with st.expander(f"Referencias circulares ({len(cycles)})"):
            st.markdown("\n".join(f"- {' > '.join(c)}" for c in cycles))

    with st.expander("Limitaciones"):
        st.markdown("\n".join(f"- {item}" for item in ref.get("limitations", []) or []))


# ---- Estructura del modelo -----------------------------------------------

def _section_model_structure(r: dict):
    s = r.get("model_structure") or {}
    if not s:
        st.info("Model structure analysis not available.")
        return

    st.caption(
        "Structural analysis of the TMDL definition files. No data is loaded or profiled: "
        "findings describe how the model is defined, not how much memory it uses."
    )
    model = s.get("model", {}) or {}
    auto = s.get("auto_date_time", {}) or {}
    summary = s.get("summary", {}) or {}
    generated = auto.get("local_date_table_count", 0) + auto.get("template_table_count", 0)
    auto_flag = model.get("auto_date_time_enabled")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Auto date/time", "Enabled" if auto_flag else "Disabled" if auto_flag is False else "Not defined")
    c2.metric("Auto date/time tables", generated, help="LocalDateTable_* and DateTableTemplate_* tables")
    c3.metric("Implicit measures", "Blocked" if model.get("discourage_implicit_measures") else "Allowed")
    c4.metric("Culture", model.get("culture") or "—")
    c5, c6, c7, c8 = st.columns(4)
    c5.metric("Security roles", summary.get("roles", 0),
              help=f"{summary.get('roles_with_row_filters', 0)} with row filters (RLS), "
                   f"{summary.get('roles_with_object_security', 0)} with object security (OLS)")
    c6.metric("User hierarchies", summary.get("user_hierarchies", 0))
    c7.metric("Calculation groups", summary.get("calculation_groups", 0))
    c8.metric("Field parameters", summary.get("field_parameters", 0))

    findings = s.get("structural_findings", []) or []
    st.subheader(f"Structural findings ({len(findings)})")
    if findings:
        f1, f2 = st.columns(2)
        severities = f1.multiselect("Severity", sorted({f["severity"] for f in findings}),
                                    default=sorted({f["severity"] for f in findings}))
        rules = f2.multiselect("Rule", sorted({f["rule_id"] for f in findings}))
        shown = [f for f in findings if f["severity"] in severities and (not rules or f["rule_id"] in rules)]
        st.dataframe(
            [{"Rule": f["rule_id"], "Severity": f["severity"], "Category": f["category"],
              "Table": f["table"], "Object": f["object"], "Finding": f["message"]} for f in shown],
            width="stretch", hide_index=True,
        )
    else:
        st.success("No structural findings.")

    with st.expander(f"Auto date/time tables ({generated})", expanded=bool(generated)):
        if generated:
            st.markdown(
                f"- **{generated}** generated tables ({auto.get('footprint_share_of_tables', 0)}% of all tables), "
                f"**{auto.get('generated_columns', 0)}** columns, **{auto.get('generated_hierarchies', 0)}** "
                f"hierarchies, **{auto.get('generated_relationships', 0)}** relationships."
            )
            st.dataframe(
                [{"Source table": c["table"], "Date column": c["column"],
                  "Generated table": c.get("local_date_table") or ""} for c in auto.get("source_columns", [])],
                width="stretch", hide_index=True,
            )
        else:
            st.write("No auto-generated date tables.")

    roles = s.get("roles", []) or []
    with st.expander(f"Security roles — RLS / OLS ({len(roles)})"):
        rows = []
        for role in roles:
            perms = role.get("table_permissions", [])
            rows.append({
                "Role": role["name"],
                "Permission": role.get("model_permission"),
                "Members": role.get("member_count", 0),
                "Secured tables": ", ".join(p["table"] for p in perms),
                "Row filters (RLS)": " | ".join(f"{p['table']}: {p['filter_expression']}" for p in perms
                                                 if p.get("has_row_filter")),
                "Object security (OLS)": "Yes" if role.get("has_object_level_security") else "No",
            })
        if rows:
            st.dataframe(rows, width="stretch", hide_index=True)
        else:
            st.write("No security roles defined.")

    hierarchies = (s.get("hierarchies", {}) or {}).get("user_defined", [])
    with st.expander(f"User-defined hierarchies ({len(hierarchies)})"):
        if hierarchies:
            st.dataframe([{"Table": h["table"], "Hierarchy": h["name"], "Levels": " > ".join(h["levels"]),
                           "Hidden": "Yes" if h.get("is_hidden") else "No"} for h in hierarchies],
                         width="stretch", hide_index=True)
        else:
            st.write("No user-defined hierarchies (auto date/time hierarchies excluded).")

    groups = s.get("calculation_groups", []) or []
    with st.expander(f"Calculation groups ({len(groups)})"):
        if groups:
            st.dataframe([{"Table": g["table"], "Precedence": g.get("precedence"), "Items": g["item_count"],
                           "Item names": ", ".join(i["name"] for i in g["items"])} for g in groups],
                         width="stretch", hide_index=True)
        else:
            st.write("No calculation groups defined.")

    params = s.get("field_parameters", []) or []
    with st.expander(f"Field parameters ({len(params)})"):
        if params:
            st.dataframe([{"Table": p["table"], "Options": p.get("field_count", 0),
                           "Distinct fields": p.get("distinct_objects", 0),
                           "Referenced fields": ", ".join(sorted({f"{f['table']}[{f['object']}]"
                                                                  for f in p.get("fields", [])}))}
                          for p in params],
                         width="stretch", hide_index=True)
        else:
            st.write("No field parameters defined.")

    perspectives = s.get("perspectives", []) or []
    cultures = s.get("cultures", []) or []
    with st.expander(f"Perspectives ({len(perspectives)}) and translations ({len(cultures)} cultures)"):
        if perspectives:
            st.dataframe([{"Perspective": p["name"], "Tables": p.get("table_count", 0)} for p in perspectives],
                         width="stretch", hide_index=True)
        else:
            st.write("No perspectives defined.")
        if cultures:
            st.dataframe([{"Culture": c["name"],
                           "Translated captions": c["translations"].get("captions", 0),
                           "Translated descriptions": c["translations"].get("descriptions", 0),
                           "Translated display folders": c["translations"].get("display_folders", 0),
                           "Linguistic metadata": "Yes" if c.get("has_linguistic_metadata") else "No"}
                          for c in cultures],
                         width="stretch", hide_index=True)

    coverage = s.get("property_coverage", {}) or {}
    with st.expander("Metadata property coverage"):
        st.caption(coverage.get("scope_note", ""))
        rows = []
        for obj in ("tables", "columns", "measures"):
            section = coverage.get(obj, {}) or {}
            for key, value in section.items():
                if isinstance(value, dict) and "count" in value:
                    rows.append({"Object": f"{obj.title()} ({section.get('total', 0)})",
                                 "Property": key.replace("_", " ").capitalize(),
                                 "Count": value["count"], "%": value.get("percentage", 0.0)})
        if rows:
            st.dataframe(rows, width="stretch", hide_index=True)


# ---- Cumplimiento --------------------------------------------------------

def _section_compliance(r: dict):
    name = r["project_name"]
    comp_path = r["reports_dir"] / "compliance_report.md"
    if comp_path.exists():
        md = comp_path.read_text(encoding="utf-8")
        st.download_button("⬇️ Descargar informe de cumplimiento (.md)", data=md.encode("utf-8"),
                           file_name=f"{name}_cumplimiento.md", mime="text/markdown",
                           key=f"dl_comp_{name}")
        st.markdown(md)
    else:
        sr = r.get("scoring_result")
        if sr is None:
            st.info("Scoring was not generated for this project.")
            return
        st.markdown(f"**Score:** {sr.global_score}/100 — Grade: **{sr.grade}**")
        if hasattr(sr, "issues") and sr.issues:
            for issue in sr.issues:
                sev = getattr(issue, "severity", "INFO")
                icon = {"CRITICAL": "🔴", "WARNING": "⚠️"}.get(sev, "ℹ️")
                st.markdown(f"{icon} **[{sev}]** {getattr(issue, 'message', str(issue))}")


# ---- Documentación -------------------------------------------------------

def _docs_zip_bytes(md: str, md_name: str, graphs_dir: Path | None) -> bytes:
    """Pack a document with the charts it links to, keeping the reports/ and graphs/ layout so ../graphs/ links resolve."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"reports/{md_name}", md.encode("utf-8"))
        if graphs_dir and graphs_dir.is_dir():
            for chart_name in sorted(set(re.findall(r"\.\./graphs/([^)\s\"']+)", md))):
                chart = graphs_dir / chart_name
                if chart.is_file():
                    zf.write(chart, f"graphs/{chart_name}")
    return buf.getvalue()


def _section_documentation(r: dict):
    name = r["project_name"]
    # (markdown, file name, include charts in a ZIP)
    docs = {
        "Resumen ejecutivo": (executive_report.build_markdown(r), f"{name}_resumen_ejecutivo", False),
        "Documentación técnica": (r.get("tech_md", ""), f"{name}_documentacion_tecnica", True),
        "Documentación extendida": (r.get("ext_md", ""), f"{name}_documentacion_extendida", True),
    }
    available = {label: doc for label, doc in docs.items() if doc[0]}

    for err in r.get("doc_errors", []):
        st.caption(f"⚠️ {err}")
    if not available:
        st.info("La documentación no se ha generado para este proyecto.")
        return

    choice = st.radio("Documento", list(available), horizontal=True, key=f"doc_choice_{name}")
    md, base_name, with_charts = available[choice]
    if with_charts:
        st.download_button("⬇️ Descargar documento con gráficos (.zip)",
                           data=_docs_zip_bytes(md, f"{base_name}.md", r.get("graphs_dir")),
                           file_name=f"{base_name}.zip", mime="application/zip",
                           key=f"dl_doc_{name}_{choice}")
    else:
        st.download_button("⬇️ Descargar en Markdown", data=md.encode("utf-8"), file_name=f"{base_name}.md",
                           mime="text/markdown", key=f"dl_doc_{name}_{choice}")
    with st.expander("📋 Texto en Markdown (copia con el botón de la esquina superior derecha)"):
        st.code(md, language="markdown")
    with st.expander("👀 Vista previa"):
        st.markdown(md)

    _section_charts(r)


def _section_charts(r: dict):
    """Render the charts generated by the pipeline (static PNG + interactive HTML when available)."""
    graphs_dir = r.get("graphs_dir")
    if not graphs_dir:
        return
    charts = [(stem, title) for stem, title in BaseDocumentationGenerator.CHART_TITLES
              if (graphs_dir / f"{stem}.png").exists()]
    if not charts:
        return

    st.markdown("#### Gráficos")
    for stem, title in charts:
        st.markdown(f"**{title}**")
        st.image(str(graphs_dir / f"{stem}.png"), width="stretch")
        html_path = graphs_dir / f"{stem}.html"
        if html_path.exists():
            with st.expander("🔎 Vista interactiva"):
                components.html(html_path.read_text(encoding="utf-8"), height=650, scrolling=True)


# ---- Instructions (landing page) -----------------------------------------

def _render_welcome() -> bool:
    """First steps: what the tool does, how to start, what you get. Returns True if the sample was requested."""
    st.markdown("### ¿Qué hace esta herramienta?")
    st.markdown(
        "Documenta automáticamente un **modelo semántico de Power BI** (proyecto `.pbip`). Lee la definición del "
        "modelo y del informe, **sin conectarse a tus datos**, y muestra en una sola página una vista previa "
        "detallada: origen de los datos, tablas, relaciones, medidas, uso, estructura y cumplimiento."
    )

    st.markdown("### Cómo empezar")
    left, right = st.columns(2)
    with left, st.container(border=True):
        st.markdown("**1. Pruébalo ahora con un ejemplo**")
        st.caption("Un pequeño proyecto de ventas con algunos problemas puestos a propósito. "
                   "No tienes que subir nada y tarda unos segundos.")
        clicked = st.button("🧪 Probar con el ejemplo", type="primary", key="sample_main")
    with right, st.container(border=True):
        st.markdown("**2. O documenta tu propio proyecto**")
        st.caption("En Power BI Desktop, guarda el informe como proyecto (*Archivo → Guardar como → "
                   "Proyecto de Power BI (.pbip)*), comprime la carpeta en un ZIP y súbelo en la barra lateral 👈.")

    st.markdown("### Qué obtienes")
    st.markdown(
        "- Una **vista previa detallada** del modelo semántico en una sola página.\n"
        "- La documentación **técnica**, **extendida** y un **resumen ejecutivo**, en Markdown, con botón de "
        "copiar y descarga.\n"
        "- El **informe de cumplimiento**, también en Markdown."
    )
    st.caption("🔒 Los archivos no se guardan: se procesan en una carpeta temporal que se borra después. Solo se lee "
               "la definición del modelo y del informe, nunca los datos de tus tablas.")
    with st.expander("Qué debe contener el ZIP"):
        _render_instructions()
    return clicked


def _render_instructions():
    st.markdown(
        """
El ZIP debe contener al menos la carpeta `.SemanticModel/definition/` con los archivos TMDL:

```
MyProject.zip
└── MyProject/
    ├── MyProject.SemanticModel/
    │   └── definition/
    │       ├── model.tmdl
    │       ├── relationships.tmdl
    │       ├── tables/
    │       │   ├── Sales.tmdl
    │       │   └── Products.tmdl
    │       └── ...
    └── MyProject.Report/       ← opcional (para analizar páginas y visuales)
        └── definition/
            └── pages/
```

**Tamaños admitidos:** de ~100 KB a ~3,3 GB.
"""
    )


# ============================================================================
# Entry point
# ============================================================================
if __name__ == "__main__":
    main()
