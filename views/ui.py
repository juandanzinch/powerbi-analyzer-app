#!/usr/bin/env python3
"""
Piezas de interfaz compartidas: modo Básico / Experto, tablas cortas con
«Ver todo», indicadores con barra de progreso y glosario.
"""

from __future__ import annotations

from typing import Iterable, List, Optional, Sequence

import streamlit as st

from insights import glossary as G

EXPERT_KEY = "expert_mode"
LIGHT = {"green": "\U0001f7e2", "amber": "\U0001f7e1", "red": "\U0001f534", "grey": "\u26aa"}
SHORT_ROWS = 8


# ---- modo Básico / Experto -------------------------------------------------

def is_expert() -> bool:
    return bool(st.session_state.get(EXPERT_KEY, False))


def render_mode_toggle() -> None:
    st.toggle(
        "\U0001f9d1\u200d\U0001f527 Modo experto",
        key=EXPERT_KEY,
        help=("**Básico**: solo lo esencial, en lenguaje sencillo; tablas cortas y sin códigos técnicos.\n\n"
              "**Experto**: todo el detalle, incluidas las pestañas técnicas, los códigos de cada "
              "hallazgo y las tablas completas."),
    )
    st.caption("Modo experto: se ve todo el detalle técnico." if is_expert()
               else "Modo básico: lo esencial, sin tecnicismos.")


def basic_columns(rows: List[dict], technical: Iterable[str]) -> List[dict]:
    """In basic mode, drop technical columns from a list of row dicts."""
    if is_expert() or not rows:
        return rows
    drop = set(technical)
    return [{k: v for k, v in r.items() if k not in drop} for r in rows]


# ---- tablas cortas -----------------------------------------------------------

def _height(n: int, cap: int = 420) -> int:
    return min(35 * n + 38, cap)


def short_table(rows: Sequence, key: str, n: int = SHORT_ROWS, label: str = "filas") -> None:
    """First ``n`` rows plus a «Ver todo» section. In expert mode, the full table at once."""
    total = len(rows)
    if not total:
        return
    if is_expert() or total <= n:
        st.dataframe(rows, width="stretch", hide_index=True, height=_height(total))
        return
    head = rows.head(n) if hasattr(rows, "head") else list(rows)[:n]
    st.dataframe(head, width="stretch", hide_index=True, height=_height(n))
    with st.expander(f"\U0001f50e Ver todo ({total} {label})"):
        st.dataframe(rows, width="stretch", hide_index=True, height=_height(total))


def short_list(items: List[str], n: int = SHORT_ROWS, code: bool = True) -> None:
    """Bulleted list with the first ``n`` items and a «Ver todo» section for the rest."""
    if not items:
        return
    fmt = (lambda x: f"- `{x}`") if code else (lambda x: f"- {x}")
    limit = len(items) if is_expert() else n
    st.markdown("\n".join(fmt(x) for x in items[:limit]))
    if len(items) > limit:
        with st.expander(f"\U0001f50e Ver todo ({len(items)})"):
            st.markdown("\n".join(fmt(x) for x in items[limit:]))


# ---- indicadores -------------------------------------------------------------

def kpi_bar(ind: dict) -> None:
    st.markdown(f"{LIGHT.get(ind['light'], '')} **{ind['label']}: {ind['pct']} %** "
                f"<span style='color:#6b7280'>· {ind['part']} de {ind['total']}</span>",
                unsafe_allow_html=True, help=ind.get("help"))
    st.progress(max(0.0, min(1.0, ind["pct"] / 100.0)))


def kpi_grid(indicators: List[dict], columns: int = 2) -> None:
    if not indicators:
        return
    cols = st.columns(columns)
    for i, ind in enumerate(indicators):
        with cols[i % columns]:
            kpi_bar(ind)


# ---- glosario ----------------------------------------------------------------

def render_glossary() -> None:
    with st.expander("\U0001f4d6 Glosario"):
        q = st.text_input("Buscar un término", key="glossary_q", placeholder="p. ej. Dual").strip().lower()
        for term in sorted(G.GLOSSARY, key=str.lower):
            text = G.definition(term)
            if q and q not in term.lower() and q not in text.lower():
                continue
            st.markdown(f"**{term}**  \n{text}")


def glossary_note(*texts: str) -> None:
    """Small «qué significa» note for the glossary terms used in ``texts``."""
    terms = G.terms_in(*texts)
    if terms:
        st.caption("\U0001f4d6 " + "  ·  ".join(f"**{t}**: {G.definition(t)}" for t in terms))


def term_help(*terms: str) -> Optional[str]:
    return G.help_text(*terms) or None
