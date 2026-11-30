"""Sidebar filter widgets. Widget state lives in ``st.session_state`` under
keys prefixed with ``f_`` so a single callback can reset everything."""

from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from .metrics import STATE_ALL, STATE_CLOSED, STATE_OPENED, Filters
from .processing import UNASSIGNED

PRESETS = ["Last 3 months", "Last 6 months", "Last 12 months", "Year to date", "All time", "Custom"]
DEFAULT_PRESET = "Last 12 months"


def _reset_filters() -> None:
    for key in [k for k in st.session_state if str(k).startswith("f_")]:
        del st.session_state[key]


def _preset_range(preset: str, first: date, today: date) -> tuple[date, date]:
    month_start = today.replace(day=1)
    if preset == "Last 3 months":
        start = (pd.Timestamp(month_start) - pd.DateOffset(months=2)).date()
    elif preset == "Last 6 months":
        start = (pd.Timestamp(month_start) - pd.DateOffset(months=5)).date()
    elif preset == "Last 12 months":
        start = (pd.Timestamp(month_start) - pd.DateOffset(months=11)).date()
    elif preset == "Year to date":
        start = today.replace(month=1, day=1)
    else:  # All time
        start = first
    return max(start, first), today


def _options(values: pd.Series) -> list[str]:
    return sorted({str(v) for v in values.dropna() if str(v)}, key=str.casefold)


def render_filters(df: pd.DataFrame, category_order: list[str]) -> Filters:
    today = pd.Timestamp.today().date()
    first = df["created_at"].min()
    first = first.date() if pd.notna(first) else today.replace(day=1)
    first = min(first, today)
    sb = st.sidebar

    sb.markdown("#### 🎛️ Filters")
    search = sb.text_input("🔎 Search by title", key="f_search", placeholder="e.g. add user, export, #42")

    preset = sb.selectbox("📅 Period", PRESETS, index=PRESETS.index(DEFAULT_PRESET), key="f_preset")
    if preset == "Custom":
        default_start, _ = _preset_range(DEFAULT_PRESET, first, today)
        picked = sb.date_input(
            "Date range", value=(default_start, today), min_value=first, max_value=today,
            key="f_range", format="YYYY-MM-DD",
        )
        if isinstance(picked, (tuple, list)) and len(picked) == 2:
            start, end = picked
        else:  # user has only clicked the first date so far
            start = picked[0] if isinstance(picked, (tuple, list)) and picked else default_start
            end = today
    else:
        start, end = _preset_range(preset, first, today)
    sb.caption(f"{start:%d %b %Y} → {end:%d %b %Y}")

    state = sb.radio("🚦 Issue status", [STATE_ALL, STATE_OPENED, STATE_CLOSED], horizontal=True, key="f_state")
    categories = sb.multiselect("🏷️ Issue category", category_order, key="f_types", placeholder="All categories")

    assignee_opts = _options(df["assignees"].explode())
    if df["assignees"].map(len).eq(0).any():
        assignee_opts = [UNASSIGNED] + assignee_opts
    assignees = sb.multiselect("👤 Assignee", assignee_opts, key="f_assignees", placeholder="Everyone")
    label_opts = _options(df["labels"].explode())
    labels = sb.multiselect(
        "🔖 GitLab label", label_opts, key="f_labels",
        placeholder="Any label" if label_opts else "No labels in this project",
        help="Shows issues carrying at least one of the selected labels.", disabled=not label_opts,
    )
    milestones = sb.multiselect("🎯 Milestone", _options(df["milestone"]), key="f_milestones",
                                placeholder="Any milestone")
    authors = sb.multiselect("✍️ Author", _options(df["author"]), key="f_authors", placeholder="Everyone")

    sb.button("↺ Reset filters", on_click=_reset_filters, width="stretch", type="secondary")

    return Filters(
        start=start, end=end, state=state, categories=categories, assignees=assignees,
        authors=authors, labels=labels, milestones=milestones, search=search,
    )
