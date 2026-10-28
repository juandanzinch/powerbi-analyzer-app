#!/usr/bin/env python3
"""
Power BI Project Analyzer — Databricks Web App (Streamlit)

Ephemeral analysis: upload ZIP → analyse → download results → cleanup.
No persistent storage. Handles projects from ~100 KB to ~3.3 GB.
"""

from __future__ import annotations

import atexit
import json
import shutil
import tempfile
import time
import zipfile
from collections import Counter
from pathlib import Path
from typing import List, Set

import streamlit as st
import matplotlib
matplotlib.use("Agg")  # headless backend — must be set before any pyplot import

from pipeline import (
    VISUALIZERS_AVAILABLE,
    clean_project_name,
    get_pbip_projects,
    run_pipeline,
)
from parsers.parse_lineage import lineage_graph, trace
from insights import build_actions, build_executive_summary
from insights import catalog as ic
from insights.actions import LIGHT_ICON
from views import questions as qv
from views import ui
from insights.indicators import build_indicators
from insights import executive_report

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
# ZIP builder for download (disk-backed for large outputs)
# ============================================================================

def build_download_zip(output_dir: Path, tmpdir: Path) -> str:
    """
    Create a ZIP of the full output directory **on disk** (not in RAM).

    Returns the path to the zip file.
    """
    zip_path = tmpdir / f"{output_dir.name}_analysis.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for fpath in sorted(output_dir.rglob("*")):
            if fpath.is_file():
                arcname = fpath.relative_to(output_dir.parent)
                zf.write(fpath, arcname)
    return str(zip_path)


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
        page_title="Power BI Project Analyzer",
        page_icon="📊",
        layout="wide",
    )

    # ------ Header --------------------------------------------------------
    st.title("📊 Analizador de proyectos Power BI")
    st.markdown(
        "Revisa tu proyecto de Power BI y te dice, en lenguaje sencillo, qué está bien, qué conviene "
        "mejorar y por dónde empezar."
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
        st.divider()
        ui.render_mode_toggle()
        ui.render_glossary()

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

        progress.progress(0.97, text="Preparando las descargas...")

        if not all_results:
            st.error("Se han omitido todos los proyectos: revisa los avisos de arriba.")
            return

        # --- Build download ZIPs on disk (not RAM) ------------------------
        for r in all_results:
            r["is_sample"] = is_sample
            r["download_zip_path"] = build_download_zip(
                r["output_dir"], tmpdir_path
            )

        # Clean up extracted input to free disk before user downloads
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
# Render results
# ============================================================================

def _render_results(all_results: list[dict]):
    """Display analysis results using tabs."""
    # Project selector if multiple
    if len(all_results) > 1:
        names = [r["project_name"] for r in all_results]
        selected = st.selectbox("Elige el proyecto", names)
        result = next(r for r in all_results if r["project_name"] == selected)
    else:
        result = all_results[0]

    if result.get("is_sample"):
        st.info("🧪 Estás viendo el **proyecto de ejemplo** (un pequeño modelo de ventas con algunos problemas "
                "puestos a propósito). Para analizar el tuyo, sube un ZIP en la barra lateral.")
    st.divider()

    actions = _get_actions(result)
    _render_downloads(result, actions)

    # Object search: one card per table / column / measure, above every question
    _safe_view("El buscador", qv.render_search, result, actions, _lineage_dot)

    # Navigation by questions; the original parser tabs live under "Detalle técnico" (expert mode)
    labels = [
        "🩺 ¿Está sano mi modelo?",
        "🧹 ¿Qué puedo limpiar o borrar?",
        "💥 ¿Qué se rompe si cambio X?",
        "🌊 ¿De dónde vienen los datos?",
        f"✅ Todas las recomendaciones ({len(actions)})",
    ]
    expert = ui.is_expert()
    if expert:
        labels.append("🛠️ Detalle técnico")
    tabs = st.tabs(labels)
    with tabs[0]:
        _tab_overview(result)
    with tabs[1]:
        _safe_view("La limpieza", qv.tab_cleanup, result, actions)
    with tabs[2]:
        _safe_view("El análisis de impacto", qv.tab_impact, result, actions, _lineage_dot)
    with tabs[3]:
        _safe_view("Los orígenes de datos", qv.tab_sources, result, actions)
    with tabs[4]:
        _tab_actions(result)
    if expert:
        with tabs[5]:
            _tab_technical(result)
    else:
        st.caption("🛠️ ¿Necesitas el detalle técnico completo (tablas, medidas, linaje, documentación)? "
                   "Activa el **Modo experto** en la barra lateral.")


def _exec_summary(result: dict, actions: list[dict]) -> tuple:
    """(pdf_bytes | None, markdown | "") for the one-page executive summary, cached on the result."""
    if "_exec_md" not in result:
        try:
            result["_exec_md"] = executive_report.build_markdown(result, actions)
        except Exception:
            result["_exec_md"] = ""
        try:
            result["_exec_pdf"] = executive_report.build_pdf(result, actions)
        except Exception:
            result["_exec_pdf"] = None
    return result.get("_exec_pdf"), result.get("_exec_md", "")


def _render_downloads(result: dict, actions: list[dict]) -> None:
    """Two downloads with different audiences: executive summary vs technical package."""
    name = result["project_name"]
    left, right = st.columns(2)
    with left, st.container(border=True):
        st.markdown("**👔 Para responsables: resumen ejecutivo**")
        st.caption("Una página con la nota, el estado de cada área, los indicadores clave y las 5 prioridades. "
                   "Sin jerga técnica.")
        pdf, md = _exec_summary(result, actions)
        b1, b2 = st.columns(2)
        if pdf:
            b1.download_button("📄 PDF (1 página)", data=pdf, file_name=f"{name}_resumen_ejecutivo.pdf",
                               mime="application/pdf", width="stretch", type="primary", key=f"dl_pdf_{name}")
        else:
            b1.caption("El PDF no se ha podido generar.")
        if md:
            b2.download_button("📝 Markdown", data=md.encode("utf-8"), file_name=f"{name}_resumen_ejecutivo.md",
                               mime="text/markdown", width="stretch", key=f"dl_md_{name}")
    with right, st.container(border=True):
        st.markdown("**🧰 Para el equipo de desarrollo: paquete técnico**")
        st.caption("ZIP con el resultado de cada analizador (JSON), la documentación técnica, el informe de "
                   "cumplimiento y los gráficos.")
        zip_path = result.get("download_zip_path", "")
        if zip_path and Path(zip_path).exists():
            with open(zip_path, "rb") as zf:
                zip_bytes = zf.read()
            st.download_button("📦 Paquete técnico (ZIP)", data=zip_bytes, file_name=f"{name}_analysis.zip",
                               mime="application/zip", width="stretch", key=f"dl_zip_{name}")
        else:
            st.warning("La descarga no está disponible. Vuelve a ejecutar el análisis.")


def _safe_view(name: str, fn, *args) -> None:
    """Render a plain-language view; a bug there must never hide the rest of the analysis."""
    try:
        fn(*args)
    except Exception as exc:
        st.warning(f"{name} no se ha podido mostrar: {exc}. El detalle completo sigue disponible en "
                   "*Detalle técnico* (Modo experto).")


def _tab_technical(result: dict) -> None:
    """The original parser-by-parser tabs, unchanged."""
    st.caption("Resultados detallados de cada analizador, para desarrolladores y revisores de Power BI. "
               "El contenido de estas pestañas se mantiene en inglés técnico, tal como lo generan los analizadores.")
    tabs = st.tabs([
        "📊 Tablas",
        "🧱 Estructura del modelo",
        "🔗 Relaciones",
        "📐 Medidas",
        "🧭 Referencias",
        "🌊 Linaje",
        "📈 Gráficos",
        "⚠️ Cumplimiento",
        "📝 Documentación",
    ])
    with tabs[0]:
        _tab_tables(result)
    with tabs[1]:
        _tab_model_structure(result)
    with tabs[2]:
        _tab_relationships(result)
    with tabs[3]:
        _tab_measures(result)
    with tabs[4]:
        _tab_references(result)
    with tabs[5]:
        _tab_lineage(result)
    with tabs[6]:
        _tab_visualizations(result)
    with tabs[7]:
        _tab_compliance(result)
    with tabs[8]:
        _tab_documentation(result)


# ---- Shared: unified actions ---------------------------------------------

def _get_actions(r: dict) -> list[dict]:
    """Plain-language actions for a result, computed once and cached on it."""
    if "_actions" not in r:
        try:
            r["_actions"] = build_actions(r)
        except Exception as exc:  # never break the page because of the summary layer
            r["_actions"] = []
            r["_actions_error"] = str(exc)
    return r["_actions"]


_LIGHT_COLOR = {"green": "#16a34a", "amber": "#d97706", "red": "#dc2626", "grey": "#6b7280"}


def _sev_label(sev: str) -> str:
    return f"{ic.SEVERITY_ICON.get(sev, '')} {sev}"


# ---- Tab: Overview (executive summary) -----------------------------------

def _tab_overview(r: dict):
    actions = _get_actions(r)
    s = build_executive_summary(r, actions)

    validation = r.get("validation")
    if validation is not None and not getattr(validation, "is_reliable", True):
        st.warning("Algunos archivos del proyecto no se han podido leer del todo, así que este resumen puede "
                   "estar incompleto. Activa el Modo experto y mira el *Resumen técnico* al final de esta página.")
    if r.get("_actions_error"):
        st.warning(f"No se ha podido preparar la lista de recomendaciones: {r['_actions_error']}")

    # -- headline: global score with traffic light ------------------------
    color = _LIGHT_COLOR[s["light"]]
    score_txt = f"{s['score']}" if s["score"] is not None else "—"
    grade_txt = f"Nota {s['grade']}" if s["grade"] else ""
    left, right = st.columns([1, 3], vertical_alignment="center")
    with left:
        st.markdown(
            f"""<div style="border:6px solid {color};border-radius:50%;width:150px;height:150px;
            display:flex;flex-direction:column;align-items:center;justify-content:center;margin:auto">
            <div style="font-size:44px;font-weight:700;color:{color};line-height:1">{score_txt}</div>
            <div style="font-size:13px;color:#6b7280">sobre 100</div>
            <div style="font-size:13px;font-weight:600;color:{color}">{grade_txt}</div></div>""",
            unsafe_allow_html=True,
        )
    with right:
        st.markdown(f"## {LIGHT_ICON[s['light']]} {s['verdict']}")
        st.markdown(s["sentence"])
        t = s["totals"]
        m1, m2, m3, m4 = st.columns(4)
        m1.metric(_sev_label(ic.HIGH), t[ic.HIGH], help=ic.SEVERITY_HELP[ic.HIGH])
        m2.metric(_sev_label(ic.MEDIUM), t[ic.MEDIUM], help=ic.SEVERITY_HELP[ic.MEDIUM])
        m3.metric(_sev_label(ic.LOW), t[ic.LOW], help=ic.SEVERITY_HELP[ic.LOW])
        m4.metric("⚡ Arreglos rápidos", t["quick_wins"], help="Acciones que suelen llevar pocos minutos.")

    # -- area cards ---------------------------------------------------------
    st.markdown("#### Cómo está cada área",
                help="Puntuación de 0 a 100 por área. 🟢 75 o más · 🟡 de 60 a 74 · 🔴 menos de 60. "
                     "Un problema de prioridad alta nunca deja una tarjeta en verde.")
    cols = st.columns(len(s["cards"]))
    for col, card in zip(cols, s["cards"]):
        with col, st.container(border=True):
            c_color = _LIGHT_COLOR[card["light"]]
            value = f"{card['score']}/100" if card["score"] is not None else (
                f"{card['actions']} por revisar" if card["actions"] else "Todo bien")
            st.markdown(f"{LIGHT_ICON[card['light']]} **{card['area']}**")
            st.markdown(f"<div style='font-size:26px;font-weight:700;color:{c_color}'>{value}</div>",
                        unsafe_allow_html=True)
            st.caption(card["description"])
            n = card["actions"]
            st.markdown(f"**{n} {'acción' if n == 1 else 'acciones'}**" if n else "Sin acciones")
            if n:
                st.caption(card["headline"])

    # -- key indicators (progress bars) -------------------------------------
    indicators = build_indicators(r)
    if indicators:
        st.markdown("#### Indicadores clave",
                    help="Porcentaje de objetos que cumplen cada buena práctica. "
                         "🟢 80 % o más · 🟡 de 50 % a 79 % · 🔴 menos de 50 %.")
        ui.kpi_grid(indicators, columns=2)

    # -- top 5 actions ------------------------------------------------------
    st.markdown("#### Las 5 cosas más importantes que hacer")
    if not s["top_actions"]:
        st.success("Nada que arreglar: el análisis no ha encontrado ningún problema.")
    for i, a in enumerate(s["top_actions"], 1):
        with st.container(border=True):
            st.markdown(f"**{i}. {ic.SEVERITY_ICON.get(a['severity'], '')} {a['title']}**")
            st.markdown(f"👉 {a['how']}")
            st.caption(f"{a['area']} · prioridad {a['severity'].lower()} · {a['effort']}")
            ui.glossary_note(a["title"], a["why"], a["how"])
    if len(actions) > len(s["top_actions"]):
        st.info(f"Mira las {len(actions)} recomendaciones, con los objetos afectados, en la pestaña "
                "**✅ Todas las recomendaciones**.")

    if s["strengths"]:
        st.markdown("#### Lo que está bien")
        st.markdown("\n".join(f"- ✔️ {x}" for x in s["strengths"]))

    if ui.is_expert():
        with st.expander("Resumen técnico (detalle de la puntuación, comprobación de archivos)"):
            _tab_summary(r)


# ---- Tab: Actions (unified list) -----------------------------------------

def _actions_csv(actions: list[dict], technical: bool = True) -> bytes:
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    header = ["Prioridad", "Área", "Esfuerzo", "Qué pasa", "Por qué importa", "Cómo arreglarlo",
              "Objetos afectados", "Cantidad"]
    w.writerow(header + (["Código técnico", "Fuente"] if technical else []))
    for a in actions:
        row = [a["severity"], a["area"], a["effort"], a["title"], a["why"], a["how"],
               "; ".join(a["objects"]), a["count"]]
        if technical:
            row += [", ".join(a["technical"]["codes"]), a["technical"]["source"]]
        w.writerow(row)
    return buf.getvalue().encode("utf-8-sig")  # BOM so Excel opens accents correctly


def _tab_actions(r: dict):
    actions = _get_actions(r)
    key = r.get("project_name", "p")
    expert = ui.is_expert()
    st.caption(
        "Todo lo que ha encontrado el análisis, en una sola lista y en lenguaje sencillo, de lo más "
        "importante a lo menos. Abre cada punto para ver por qué importa, cómo arreglarlo y qué objetos "
        "afecta." + (" Los códigos técnicos están al final de cada punto." if expert else "")
    )
    if not actions:
        st.success("Nada que arreglar: el análisis no ha encontrado ningún problema.")
        return

    # indicators: how much of the list is important / quick
    t = {s_: sum(1 for a in actions if a["severity"] == s_) for s_ in ic.SEVERITIES}
    quick = sum(1 for a in actions if a["effort"] == ic.QUICK)
    k1, k2 = st.columns(2)
    with k1:
        ui.kpi_bar({"label": "Arreglos rápidos", "pct": round(100 * quick / len(actions)), "part": quick,
                    "total": len(actions), "light": "green",
                    "help": "Recomendaciones que suelen llevar pocos minutos: buen sitio por donde empezar."})
    with k2:
        ui.kpi_bar({"label": "Prioridad alta", "pct": round(100 * t[ic.HIGH] / len(actions)), "part": t[ic.HIGH],
                    "total": len(actions), "light": "red" if t[ic.HIGH] else "green",
                    "help": ic.SEVERITY_HELP[ic.HIGH]})

    areas_present = [a for a in ic.AREAS if any(x["area"] == a for x in actions)]
    f1, f2, f3 = st.columns([2, 3, 3])
    sev = f1.multiselect("Prioridad", ic.SEVERITIES, default=ic.SEVERITIES, format_func=_sev_label,
                         key=f"act_sev_{key}")
    areas = f2.multiselect("Área", areas_present, default=areas_present, key=f"act_area_{key}")
    query = f3.text_input("Buscar", placeholder="Tabla, medida o palabra clave", key=f"act_q_{key}").strip().lower()
    quick_only = st.toggle("⚡ Solo arreglos rápidos", key=f"act_quick_{key}")

    def _match(a: dict) -> bool:
        if a["severity"] not in sev or a["area"] not in areas:
            return False
        if quick_only and a["effort"] != ic.QUICK:
            return False
        if query:
            hay = " ".join([a["title"], a["why"], a["how"], " ".join(a["objects"]),
                            " ".join(a["technical"]["codes"])]).lower()
            return query in hay
        return True

    shown = [a for a in actions if _match(a)]
    h1, h2 = st.columns([3, 1], vertical_alignment="center")
    h1.markdown(f"Se muestran **{len(shown)}** de {len(actions)} recomendaciones")
    h2.download_button("⬇️ Descargar en CSV", data=_actions_csv(shown, technical=expert),
                       file_name=f"{key}_recomendaciones.csv", mime="text/csv", width="stretch",
                       key=f"act_csv_{key}")

    for a in shown:
        n_obj = len(a["objects"])
        header = f"{ic.SEVERITY_ICON.get(a['severity'], '')} {a['title']}"
        with st.expander(header):
            st.caption(f"{a['area']} · prioridad {a['severity'].lower()} · {a['effort']}")
            c1, c2 = st.columns(2)
            with c1:
                st.markdown("**Por qué importa**")
                st.markdown(a["why"] or "—")
            with c2:
                st.markdown("**Cómo arreglarlo**")
                st.markdown(a["how"] or "—")
            ui.glossary_note(a["title"], a["why"], a["how"])
            if n_obj:
                st.markdown(f"**Objetos afectados ({n_obj})**")
                if n_obj <= ui.SHORT_ROWS:
                    st.markdown("\n".join(f"- `{o}`" for o in a["objects"]))
                else:
                    ui.short_table([{"Objeto": o} for o in a["objects"]], key=f"act_obj_{key}_{a['id']}",
                                   label="objetos")
            if not expert:
                continue
            tech = a["technical"]
            if st.toggle("Ver detalle técnico", key=f"act_tech_{key}_{a['id']}"):
                st.caption(f"Fuente: {tech['source']} · Código: {', '.join(tech['codes'])}")
                if tech["details"]:
                    st.code("\n".join(tech["details"][:100]), language=None)


# ---- Tab: Summary --------------------------------------------------------

def _tab_summary(r: dict):
    sr = r.get("scoring_result")

    if sr:
        grade = sr.grade
        score = sr.global_score
        color = {"A": "green", "B": "green", "C": "orange", "D": "red", "F": "red"}.get(grade, "grey")
        st.markdown(f"### Model Health: :{color}[{grade}] — {score}/100")
    else:
        st.markdown("### Model Health: *scoring unavailable*")
        if r.get("scoring_error"):
            st.caption(f"⚠️ {r['scoring_error']}")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Tables", len(r.get("tables", [])))
    c2.metric("Relationships", len(r.get("relationships", [])))
    c3.metric("Measures", len(r.get("measures", [])))
    c4.metric("Pages", len(r.get("pages", [])))

    _render_enrichment_note(r.get("enrichment") or {})

    if sr:
        st.divider()
        i1, i2, i3 = st.columns(3)
        i1.metric("Critical Issues", sr.critical_count)
        i2.metric("Warnings", sr.warning_count)
        i3.metric("Info", sr.info_count)

    # Parse validation warnings
    validation = r.get("validation")
    if validation and validation.issues:
        st.divider()
        st.subheader("Parse Validation")
        if not validation.is_reliable:
            st.error(
                "The analysis may be **unreliable** due to parse issues. "
                "Review the warnings below before trusting the score."
            )
        for vi in validation.issues:
            icon = {"CRITICAL": "\U0001f534", "WARNING": "\u26a0\ufe0f"}.get(vi.severity, "\u2139\ufe0f")
            st.markdown(f"{icon} **[{vi.code}]** {vi.message}")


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


# ---- Tab: Tables ---------------------------------------------------------

def _tab_tables(r: dict):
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
        "Column usage comes from the References tab (direct report use + use through measures)."
    )


# ---- Tab: Model Structure ------------------------------------------------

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


def _tab_model_structure(r: dict):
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
              "Table": f["table"], "Object": f["object"], "Finding": f["message"],
              "Recommendation": f["recommendation"]} for f in shown],
            width="stretch", hide_index=True,
        )
    else:
        st.success("No structural findings.")

    with st.expander(f"Auto date/time tables ({generated})", expanded=bool(generated)):
        if generated:
            st.markdown(
                f"- **{generated}** generated tables ({auto.get('footprint_share_of_tables', 0)}% of all tables), "
                f"**{auto.get('generated_columns', 0)}** columns, **{auto.get('generated_hierarchies', 0)}** "
                f"hierarchies, **{auto.get('generated_relationships', 0)}** relationships.\n"
                f"- {auto.get('recommendation')}"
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


# ---- Tab: Relationships --------------------------------------------------

def _tab_relationships(r: dict):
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
    st.caption("The interactive relationship graph is available in the Visualizations tab.")


# ---- Tab: Measures -------------------------------------------------------

def _tab_measures(r: dict):
    measures = r.get("measures", [])
    if not measures:
        st.info("No measures found.")
        return

    rows = []
    for m in measures:
        codes = [a["code"] for a in (m.get("antipattern_analysis") or {}).get("antipatterns", [])]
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
            "Anti-patterns": ", ".join(codes),
        })
    st.dataframe(rows, width="stretch", hide_index=True)
    st.caption("**Usage status** and **Visuals affected** are explained in the References tab. "
               "The interactive measure reference network is available in the Visualizations tab.")


# ---- Tab: References -----------------------------------------------------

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


def _tab_references(r: dict):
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
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Longest measure chain", g.get("max_chain_depth", 0), help=" > ".join(g.get("longest_chain", [])))
    c2.metric("Circular references", g.get("cycle_count", 0))
    c3.metric("Report fields missing in model", summary.get("broken_report_fields", len(
        (ref.get("report", {}) or {}).get("broken_references", []))))
    c4.metric("Unresolved DAX references", summary.get("unresolved_dax_references", 0))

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

    ap = ref.get("antipatterns", {}) or {}
    catalog = ap.get("catalog", {}) or {}
    with st.expander(f"DAX anti-patterns ({len(ap.get('items', []) or [])} findings)"):
        st.dataframe([{"Code": code, "Pattern": catalog.get(code, {}).get("name", ""),
                       "Severity": catalog.get(code, {}).get("severity", ""), "Objects": n,
                       "Fix": catalog.get(code, {}).get("fix", "")}
                      for code, n in sorted((ap.get("by_code", {}) or {}).items())],
                     width="stretch", hide_index=True)
        st.dataframe([{"Code": i["code"], "Severity": i["severity"], "Type": i.get("object_type", ""),
                       "Object": f"{i.get('table', '')}[{i.get('object', '')}]",
                       "Detail": "; ".join(i.get("details", []) or [])} for i in ap.get("items", []) or []],
                     width="stretch", hide_index=True)

    review = ref.get("calculated_column_review", []) or []
    with st.expander(f"Calculated column review ({len(review)})"):
        st.dataframe([{"Code": c["code"], "Column": f"{c['table']}[{c['column']}]", "Finding": c["finding"]}
                      for c in review], width="stretch", hide_index=True)

    dup = ref.get("duplicates", {}) or {}
    groups = [("Identical logic", grp) for grp in dup.get("identical_groups", []) or []] + \
             [("Same structure, different literals", grp) for grp in dup.get("same_structure_groups", []) or []]
    with st.expander(f"Duplicate measures ({len(groups)} groups)"):
        st.caption("Expressions compared after removing comments, spacing and variable names. "
                   "'Same structure' differs only in literal values (numbers, strings).")
        st.dataframe([{"Kind": kind_, "Measures": ", ".join(m["name"] for m in grp["measures"]),
                       "Expression": grp.get("expression", "")} for kind_, grp in groups],
                     width="stretch", hide_index=True)

    bridges = g.get("bridge_measures", []) or []
    with st.expander(f"Bridge measures ({len(bridges)})"):
        st.caption("Measures that many dependency paths pass through: changing them affects many other measures.")
        st.dataframe([{"Measure": b["name"], "Table": b["table"], "Depends on": b.get("depends_on", 0),
                       "Used by": b.get("used_by", 0)} for b in bridges],
                     width="stretch", hide_index=True)
        if g.get("cycles"):
            st.markdown("**Circular references:**\n" + "\n".join(f"- {' > '.join(c)}" for c in g["cycles"]))

    broken = (ref.get("report", {}) or {}).get("broken_references", []) or []
    with st.expander(f"Report fields missing from the model ({len(broken)})"):
        st.caption("Fields referenced by the report definition that do not exist in this semantic model "
                   "(renamed or deleted). Visuals or bookmarks using them show errors or are stale.")
        st.dataframe([{"Field": f"{b.get('table', '')}[{b.get('name', '')}]", "Occurrences": b.get("occurrences", 1),
                       "Used as": ", ".join(_CONSUMER_LABELS.get(k, k) for k in (b.get("consumer_types") or {})),
                       "Pages": ", ".join(b.get("pages", []) or []), "Bookmarks": b.get("bookmarks", 0)}
                      for b in broken], width="stretch", hide_index=True)

    with st.expander("Limitations"):
        st.markdown("\n".join(f"- {item}" for item in ref.get("limitations", []) or []))


# ---- Tab: Lineage --------------------------------------------------------

_LINEAGE_COLORS = {
    "source_system": "#455A64", "source_object": "#1565C0", "source_column": "#64B5F6",
    "parameter": "#8E24AA", "query": "#EF6C00", "table": "#2E7D32", "column": "#81C784",
    "measure": "#F9A825", "calculation_item": "#FBC02D", "visual": "#C62828", "page": "#6D4C41",
    "bookmark": "#9E9E9E", "report": "#9E9E9E",
}
_LINEAGE_MAX_DOT_NODES = 120


def _lineage_dot(sub, focus: str) -> str:
    def q(text) -> str:
        return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"')[:60] + '"'

    ranks = ["source_system", "source_object", "source_column", "parameter", "query", "table", "column",
             "measure", "calculation_item", "visual", "page", "bookmark", "report"]
    lines = ["digraph L {", "rankdir=LR; node [shape=box, style=\"rounded,filled\", fontcolor=white, fontsize=10];"]
    ids = {n: f"n{i}" for i, n in enumerate(sub.nodes)}
    for n, d in sub.nodes(data=True):
        color = _LINEAGE_COLORS.get(d.get("type"), "#607D8B")
        border = ", penwidth=3, color=black" if n == focus else ""
        lines.append(f"{ids[n]} [label={q(d.get('label', n))}, fillcolor={q(color)}{border}];")
    for t in ranks:
        same = [ids[n] for n, d in sub.nodes(data=True) if d.get("type") == t]
        if same:
            lines.append("{rank=same; " + "; ".join(same) + "}")
    for u, v in sub.edges:
        lines.append(f"{ids[u]} -> {ids[v]};")
    lines.append("}")
    return "\n".join(lines)


def _tab_lineage(r: dict):
    lin, pq, stg = r.get("lineage") or {}, r.get("power_query") or {}, r.get("storage") or {}
    if not lin:
        st.info("Lineage analysis not available. Re-run the analysis.")
        return

    st.caption(
        "Structural lineage from the M code, partitions, DAX and report files: source system > source object > "
        "Power Query query > table > column > measure > visual > page. Sources are not contacted. "
        "Each link has a confidence: declared (model/report files), parsed (M or SQL text) or inferred "
        "(column name match)."
    )
    s = lin.get("summary", {}) or {}
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Source systems", s.get("source_systems", 0))
    c2.metric("Source objects", s.get("source_objects", 0),
              help=f"{s.get('source_objects_used_in_report', 0)} reach a visual, page or bookmark")
    c3.metric("Tables with a source", f"{s.get('tables_with_source', 0)} / {len(lin.get('tables', []))}")
    c4.metric("Columns linked to a source column",
              f"{s.get('data_columns_with_source_column', 0)} / {s.get('data_columns', 0)}",
              help="Database sources only; matched by column name (inferred).")

    explorer, sources_tab, pq_tab, storage_tab = st.tabs(
        ["Explorer", "Sources & parameters", "Power Query", "Storage modes"])

    node_types = lin.get("node_types", {}) or {}
    with explorer:
        g = lineage_graph(lin)
        present = [t for t in node_types if any(d.get("type") == t for _, d in g.nodes(data=True))]
        c1, c2 = st.columns([1, 2])
        ntype = c1.selectbox("Object type", present, format_func=lambda t: node_types.get(t, t),
                             index=present.index("table") if "table" in present else 0, key="lin_type")
        candidates = sorted((n for n, d in g.nodes(data=True) if d.get("type") == ntype),
                            key=lambda n: str(g.nodes[n].get("label", n)).lower())
        if not candidates:
            st.info("No objects of this type.")
        else:
            focus = c2.selectbox("Object", candidates, format_func=lambda n: str(g.nodes[n].get("label", n)),
                                 key="lin_obj")
            c1, c2 = st.columns([1, 2])
            direction = c1.radio("Direction", ["both", "up", "down"], horizontal=True, key="lin_dir",
                                 format_func={"both": "Both", "up": "Upstream (where it comes from)",
                                              "down": "Downstream (what it feeds)"}.get)
            default_types = ["source_system", "source_object", "parameter", "query", "table", "page"]
            show = c2.multiselect("Object types in the diagram", present, default=[t for t in default_types if t in present],
                                  format_func=lambda t: node_types.get(t, t), key="lin_show")
            full = trace(g, focus, direction)
            counts = Counter(d.get("type") for n, d in full.nodes(data=True) if n != focus)
            st.dataframe([{"Object type": node_types.get(t, t), "Upstream" if direction == "up" else
                           "Downstream" if direction == "down" else "Connected": counts.get(t, 0)}
                          for t in node_types if counts.get(t)], width="stretch", hide_index=True)
            sub = trace(g, focus, direction, types=set(show) | {ntype})
            if sub.number_of_nodes() > _LINEAGE_MAX_DOT_NODES:
                st.warning(f"The diagram would have {sub.number_of_nodes()} objects. Remove object types "
                           f"(e.g. columns, measures, visuals) to see it; the list below shows all of them.")
            elif sub.number_of_nodes() > 1:
                st.graphviz_chart(_lineage_dot(sub, focus), width="stretch")
            with st.expander(f"Connected objects ({full.number_of_nodes() - 1})"):
                st.dataframe(sorted(({"Type": node_types.get(d.get("type"), d.get("type")),
                                      "Object": d.get("label", n)} for n, d in full.nodes(data=True) if n != focus),
                                    key=lambda x: (x["Type"], str(x["Object"]))),
                             width="stretch", hide_index=True)
            st.caption("Edges of the selected object")
            st.dataframe([{"From": g.nodes[u].get("label", u), "To": g.nodes[v].get("label", v),
                           "Link": d.get("kind"), "Confidence": d.get("confidence")}
                          for u, v, d in list(g.in_edges(focus, data=True)) + list(g.out_edges(focus, data=True))],
                         width="stretch", hide_index=True)

    with sources_tab:
        params = pq.get("parameters", []) or []
        st.subheader("Parameters")
        if params:
            st.dataframe([{"Parameter": p["name"], "Type": p.get("type"), "Current value": str(p.get("value")),
                           "Used by": ", ".join(p.get("used_by", []) or []) or "Not used by any query"}
                          for p in params], width="stretch", hide_index=True)
        else:
            st.caption("No Power Query parameters.")
        st.subheader("Source objects and report impact")
        st.dataframe([{"Source object": x["object"], "System": x["system"], "Type": x.get("source_type"),
                       "Queries": ", ".join(x.get("queries", [])), "Tables": ", ".join(x.get("tables", [])),
                       "Measures": x.get("measures", 0), "Visuals": x.get("visuals", 0),
                       "Pages": ", ".join(x.get("pages", [])), "Reaches report": x.get("used_in_report")}
                      for x in lin.get("sources", [])], width="stretch", hide_index=True)
        st.subheader("Tables")
        st.dataframe([{"Table": t["table"], "Storage mode": t.get("storage_mode"),
                       "Source objects": ", ".join(t.get("source_objects", [])),
                       "Queries": ", ".join(t.get("queries", [])), "Parameters": ", ".join(t.get("parameters", [])),
                       "From tables (DAX)": ", ".join(t.get("upstream_tables", [])),
                       "Visuals": t.get("visuals", 0), "Pages": len(t.get("pages", []))}
                      for t in lin.get("tables", [])], width="stretch", hide_index=True)
        with st.expander("Limitations"):
            st.markdown("\n".join(f"- {item}" for item in lin.get("limitations", []) or []))

    with pq_tab:
        if not pq:
            st.info("Power Query analysis not available.")
        else:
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

    with storage_tab:
        if not stg:
            st.info("Storage analysis not available.")
        else:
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


# ---- Tab: Visualizations -------------------------------------------------

_CHART_TITLES = {
    "complexity_heatmap": "Complexity & performance profile",
    "relationship_graph": "Relationship graph",
    "measure_dependency": "Measure reference network",
    "schema_distribution": "Schema distribution",
    "datatype_distribution": "Column data types",
}

def _html_frame(html: str, height: int) -> None:
    """Embed a self-contained HTML page (interactive graphs).

    ``st.iframe`` replaces the deprecated ``components.html`` in recent Streamlit
    releases; fall back to the old API on versions that do not have it yet.
    """
    if hasattr(st, "iframe"):
        st.iframe(html, height=height)
    else:  # pragma: no cover - older Streamlit
        import streamlit.components.v1 as components
        components.html(html, height=height, scrolling=False)


def _tab_visualizations(r: dict):
    if not VISUALIZERS_AVAILABLE:
        st.warning("Visualization libraries are not installed.")
        return

    graphs_dir = r["graphs_dir"]
    pngs = [graphs_dir / f"{stem}.png" for stem in _CHART_TITLES if (graphs_dir / f"{stem}.png").exists()]
    if not pngs:
        st.info("No visualizations were generated.")
        for err in r.get("viz_errors", []):
            st.caption(f"⚠️ {err}")
        return

    for png in pngs:
        st.subheader(_CHART_TITLES.get(png.stem, png.stem.replace("_", " ").title()))
        html_path = png.with_suffix(".html")
        if not html_path.exists():
            st.image(str(png), width="stretch")
            continue

        html = html_path.read_text(encoding="utf-8")
        interactive, static = st.tabs(["Interactive", "Static"])
        with interactive:
            _html_frame(html, height=780)
            st.download_button("Download interactive HTML", data=html, file_name=html_path.name,
                               mime="text/html", key=f"dl_{png.stem}")
        with static:
            st.image(str(png), width="stretch")

    for err in r.get("viz_errors", []):
        st.caption(f"⚠️ {err}")


# ---- Tab: Compliance -----------------------------------------------------

def _tab_compliance(r: dict):
    comp_path = r["reports_dir"] / "compliance_report.md"
    if comp_path.exists():
        st.markdown(comp_path.read_text(encoding="utf-8"))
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


# ---- Tab: Documentation --------------------------------------------------

def _tab_documentation(r: dict):
    tech = r.get("tech_md", "")
    ext = r.get("ext_md", "")

    if tech or ext:
        doc_tab = st.radio("Document", ["Technical Summary", "Extended Analysis"], horizontal=True)
        if doc_tab == "Technical Summary":
            st.markdown(tech if tech else "*Not generated.*")
        else:
            st.markdown(ext if ext else "*Not generated.*")
    else:
        st.info("Documentation was not generated for this project.")

    for err in r.get("doc_errors", []):
        st.caption(f"⚠️ {err}")


# ---- Instructions (landing page) -----------------------------------------

def _render_welcome() -> bool:
    """First steps: what the tool does, how to start, what you get. Returns True if the sample was requested."""
    st.markdown("### ¿Qué hace esta herramienta?")
    st.markdown("Lee los archivos de tu proyecto de Power BI (el modelo y el informe), **sin conectarse a tus "
                "datos**, y responde a cuatro preguntas:")
    questions = [
        ("🩺", "¿Está sano mi modelo?", "Una nota de 0 a 100, un semáforo por área y las 5 cosas más "
                                      "importantes que hacer."),
        ("🧹", "¿Qué puedo limpiar?", "Medidas, columnas y consultas que nadie usa y que puedes borrar."),
        ("💥", "¿Qué se rompe si cambio X?", "Para cualquier tabla, columna o medida: qué visuales, páginas y "
                                           "medidas dependen de ella."),
        ("🌊", "¿De dónde vienen los datos?", "Los sistemas de origen y cómo se carga cada tabla."),
    ]
    for col, (icon, q, a) in zip(st.columns(4), questions):
        with col, st.container(border=True):
            st.markdown(f"**{icon} {q}**")
            st.caption(a)

    st.markdown("### Cómo empezar")
    left, right = st.columns(2)
    with left, st.container(border=True):
        st.markdown("**1. Pruébalo ahora con un ejemplo**")
        st.caption("Un pequeño proyecto de ventas con algunos problemas puestos a propósito. "
                   "No tienes que subir nada y tarda unos segundos.")
        clicked = st.button("🧪 Probar con el ejemplo", type="primary", key="sample_main")
    with right, st.container(border=True):
        st.markdown("**2. O analiza tu propio proyecto**")
        st.caption("En Power BI Desktop, guarda el informe como proyecto (*Archivo → Guardar como → "
                   "Proyecto de Power BI (.pbip)*), comprime la carpeta en un ZIP y súbelo en la barra lateral 👈.")

    st.markdown("### Qué obtienes")
    st.markdown(
        "- Las respuestas en pantalla, con un buscador para ver la ficha de cualquier tabla, columna o medida.\n"
        "- 👔 Un **resumen ejecutivo de una página** (PDF) para responsables.\n"
        "- 🧰 Un **paquete técnico** (ZIP) para el equipo de desarrollo.\n"
        "- 🧑‍🔧 Si eres desarrollador, activa el **Modo experto** en la barra lateral para ver todo el detalle."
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
