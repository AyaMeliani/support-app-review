"""Sparrow - GitLab Issues Analytics (Streamlit entry point / UI layer).

Run with:  streamlit run app.py

Layers:  gitlab_client (API) -> processing (cleaning) -> classifier (categories)
         -> metrics (analytics) -> charts (Plotly) -> components + this file (UI)
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from sparrow_dashboard import charts
from sparrow_dashboard import components as ui
from sparrow_dashboard import metrics as m
from sparrow_dashboard import theme as t
from sparrow_dashboard.classifier import CONFIDENCE_ORDER, LOW, ClassifierConfig, discover_patterns
from sparrow_dashboard.comparison import before_after, legacy_categories, random_sample
from sparrow_dashboard.config import ConfigError, Settings, load_settings
from sparrow_dashboard.filters_ui import render_filters
from sparrow_dashboard.gitlab_client import GitLabClient, GitLabError, ProjectSnapshot
from sparrow_dashboard.processing import build_issues_frame, data_quality_notes, label_usage

APP_TITLE = "🚀 Sparrow — GitLab Issues Analytics"
APP_SUBTITLE = "Overview of issue activity, trends and workload"
PLOTLY_CONFIG = {"displaylogo": False, "modeBarButtonsToRemove": ["lasso2d", "select2d", "autoScale2d"]}

st.set_page_config(page_title="Sparrow · GitLab Issues Analytics", page_icon="🚀", layout="wide")
ui.inject_css()


# --------------------------------------------------------------------------- #
# Data loading (cached)
# --------------------------------------------------------------------------- #
def _fetch_snapshot(settings: Settings) -> ProjectSnapshot:
    if settings.demo_mode:
        from sparrow_dashboard.demo import demo_snapshot

        return demo_snapshot()
    return GitLabClient(settings).fetch_snapshot()


@st.cache_data(show_spinner=False)
def _build_frame(_snapshot: ProjectSnapshot, fetched_at: datetime, categories_file: str,
                 rules_version: tuple[float, float], tz: str) -> pd.DataFrame:
    """Cached per refresh and per version of the rules / overrides files (``_snapshot`` is not hashed)."""
    return build_issues_frame(_snapshot.issues, ClassifierConfig.from_file(Path(categories_file)), tz)


@st.cache_data(show_spinner=False)
def _legacy_categories(_snapshot: ProjectSnapshot, fetched_at: datetime) -> list[str] | None:
    """Categories of the v1 engine, for the before/after comparison."""
    return legacy_categories(_snapshot.issues)


def _mtime(path: Path) -> float:
    return path.stat().st_mtime if path.exists() else 0.0


def _fatal(message: str, detail: str | Exception | None = None) -> None:
    ui.header(APP_TITLE, APP_SUBTITLE, [])
    st.error(message)
    if detail:
        with st.expander("Technical details"):
            st.exception(detail) if isinstance(detail, Exception) else st.code(detail)
    st.stop()


def _show_setup_help(error: str) -> None:
    ui.header(APP_TITLE, APP_SUBTITLE, ["Setup required"])
    st.error(f"**Configuration needed.** {error}")
    st.markdown(
        """
        Set these variables in a `.env` file (copy `.env.example`), as environment
        variables, or in `.streamlit/secrets.toml`:

        | Variable | Example |
        |---|---|
        | `GITLAB_URL` | `https://gitlab.com` or your self-hosted URL |
        | `GITLAB_TOKEN` | Personal Access Token with the `read_api` scope |
        | `GITLAB_PROJECT_ID` | `12345`, `my-group/sparrow` or the project URL |

        Then refresh the page. To preview the dashboard with synthetic data, set
        `SPARROW_DEMO_MODE=true`. See the README for details.
        """
    )
    st.stop()


def _fmt_days(value: float | None) -> str:
    if value is None or pd.isna(value):
        return "–"
    return f"{value:.1f}" if value < 100 else f"{value:.0f}"


def _now(tz: str) -> pd.Timestamp:
    try:
        return pd.Timestamp.now(tz=tz).tz_localize(None)
    except Exception:
        return pd.Timestamp.now(tz="UTC").tz_localize(None)


def _chart(fig) -> None:
    st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)


# --------------------------------------------------------------------------- #
# Load
# --------------------------------------------------------------------------- #
try:
    settings = load_settings()
except ConfigError as exc:
    _show_setup_help(str(exc))

fetch_cached = st.cache_data(ttl=settings.cache_ttl_seconds, show_spinner=False)(_fetch_snapshot)

with st.sidebar:
    st.markdown('<div class="sp-side-brand">🚀 Sparrow Analytics</div>', unsafe_allow_html=True)
    if st.button("🔄 Refresh data", width="stretch",
                 help="Fetch the latest issues from GitLab now instead of waiting for the cache to expire."):
        fetch_cached.clear()
        _build_frame.clear()
        _legacy_categories.clear()

try:
    with st.spinner("Loading issues from GitLab… (large projects can take a minute on first load)"):
        snapshot = fetch_cached(settings)
except GitLabError as exc:
    _fatal(exc.user_message, exc.detail)
except Exception as exc:  # unexpected - still show something readable
    _fatal("Unexpected error while loading GitLab data. Try **Refresh data**; if it persists, check the logs.", exc)

try:
    classifier = ClassifierConfig.from_file(settings.categories_file)
    overrides_file = settings.categories_file.with_name("overrides.toml")
    rules_version = (_mtime(settings.categories_file), _mtime(overrides_file))
    df = _build_frame(snapshot, snapshot.fetched_at, str(settings.categories_file), rules_version, settings.timezone)
except Exception as exc:
    _fatal(f"Could not apply the classification rules in `{settings.categories_file}`: {exc}", exc)

project_name = snapshot.project.get("name_with_namespace") or snapshot.project.get("name") or settings.project_ref
project_url = snapshot.project.get("web_url")
fetched_local = pd.Timestamp(snapshot.fetched_at)
try:
    fetched_local = fetched_local.tz_convert(settings.timezone)
except Exception:
    pass
now = _now(settings.timezone)

with st.sidebar:
    st.markdown(
        f'<div class="sp-side-meta">Project: <b>{project_name}</b><br>'
        f'Updated {fetched_local:%d %b %Y, %H:%M} ({settings.timezone})<br>'
        f'Auto-refresh every {settings.cache_ttl_seconds // 60} min</div>', unsafe_allow_html=True)
    st.divider()

if df.empty:
    ui.header(APP_TITLE, APP_SUBTITLE, [f"🔄 Refreshed {fetched_local:%d %b %Y, %H:%M}"], (project_name, project_url))
    ui.empty_state("GitLab returned no issues for this project.",
                   "Check that issues are enabled, that GITLAB_PROJECT_ID points to the right project, and that "
                   "GITLAB_ISSUES_CREATED_AFTER is not excluding everything.", icon="📭")
    st.stop()

category_order = classifier.ordered_names(df["category"].unique())
colors = classifier.color_map(category_order)

filters = render_filters(df, category_order)
if filters.start > filters.end:
    st.error("The start date must be before the end date.")
    st.stop()

base = m.apply_attribute_filters(df, filters)
months = m.month_index(filters.start, filters.end)
created = m.created_between(base, filters.start_ts, filters.end_exclusive_ts)
closed = m.closed_between(base, filters.start_ts, filters.end_exclusive_ts)
kpis = m.compute_kpis(base, filters, now, data_start=df["created_at"].min())
prev_ok, start_ok = kpis.prev_period_covered, kpis.period_start_covered

# --------------------------------------------------------------------------- #
# HEADER
# --------------------------------------------------------------------------- #
ui.header(
    APP_TITLE, APP_SUBTITLE,
    [
        f"📅 {filters.start:%d %b %Y} → {filters.end:%d %b %Y}",
        f"🔄 Last refresh {fetched_local:%d %b %Y, %H:%M}",
        f"🧾 {len(base):,} of {len(df):,} issues match the filters",
    ],
    (project_name, project_url),
)
for warning in snapshot.warnings:
    st.info(warning, icon="ℹ️")

# --------------------------------------------------------------------------- #
# KPI CARDS
# --------------------------------------------------------------------------- #
ui.kpi_cards([
    ui.Kpi("Total issues", f"{kpis.created_in_period:,}", "📥", t.BLUE, t.BLUE_SOFT,
           delta=m.pct_change(kpis.created_in_period, kpis.created_prev_period) if prev_ok else None,
           delta_good_when_up=None,
           foot="vs previous period" if prev_ok and kpis.created_prev_period else "created in the period",
           help="Issues created in the selected period, compared with the same-length period just before."),
    ui.Kpi("Open issues", f"{kpis.open:,}", "🟠", t.ORANGE, t.ORANGE_SOFT,
           delta=m.pct_change(kpis.open, kpis.open_at_period_start) if start_ok else None,
           delta_good_when_up=False,
           foot="vs start of period" if start_ok and kpis.open_at_period_start else "open right now",
           help="Issues open right now, compared with the number open when the period started."),
    ui.Kpi("Closed issues", f"{kpis.closed_in_period:,}", "✅", t.GREEN, t.GREEN_SOFT,
           delta=m.pct_change(kpis.closed_in_period, kpis.closed_prev_period) if prev_ok else None,
           delta_good_when_up=True,
           foot="vs previous period" if prev_ok and kpis.closed_prev_period else "closed in the period",
           help="Issues closed during the selected period (whenever they were created)."),
    ui.Kpi("Issues this month", f"{kpis.this_month:,}", "🗓️", t.TEAL, t.TEAL_SOFT,
           delta=m.pct_change(kpis.this_month, kpis.last_month_same_days), delta_good_when_up=None,
           foot="vs same days of last month" if kpis.last_month_same_days else f"since 1 {now:%B}",
           help="Created since the 1st of the current month, compared with the same number of days last month."),
    ui.Kpi("Avg resolution time", _fmt_days(kpis.avg_resolution_days), "⏱️", t.PURPLE, t.PURPLE_SOFT,
           unit="days" if kpis.avg_resolution_days is not None else "",
           delta=m.pct_change(kpis.avg_resolution_days, kpis.prev_avg_resolution_days) if prev_ok else None,
           delta_good_when_up=False,
           foot="vs previous period" if prev_ok and kpis.prev_avg_resolution_days else
           (f"{kpis.resolved_sample} issue(s) closed" if kpis.resolved_sample else "no issue closed in period"),
           help="Average days from creation to closure, for issues closed in the selected period."),
    ui.Kpi("Need attention", f"{kpis.stale_open:,}", "🚨", t.RED, t.RED_SOFT,
           foot=f"open > {m.STALE_DAYS} days · {kpis.unassigned_open} unassigned",
           help=f"Open issues created more than {m.STALE_DAYS} days ago. Also shows open issues with no assignee."),
])
if 0 < kpis.resolved_sample < 5:
    st.caption("⚠️ Resolution time is based on fewer than 5 closed issues.")

# --------------------------------------------------------------------------- #
# MAIN CHART - monthly evolution by category
# --------------------------------------------------------------------------- #
created_by_month = m.monthly_counts(created, "created_month", months)
closed_by_month = m.monthly_counts(closed, "closed_month", months)
matrix = m.monthly_by_category(created, months, category_order)

ui.section("Monthly issue evolution", "Issues created each month, split by category — the number above each bar "
           "is the monthly total.", "📊", t.BLUE_SOFT)
with st.container(key="card_main"):
    if created.empty:
        ui.empty_state("No issues created in the selected period.")
    else:
        left, right = st.columns([5, 1])
        with left:
            counts = created["category"].value_counts().to_dict()
            ui.category_badges([c for c in category_order if c in counts], colors, counts)
        mode = right.segmented_control("View", ["Count", "Share %"], default="Count", key="stack_mode",
                                       label_visibility="collapsed") or "Count"
        _chart(charts.stacked_category_chart(matrix, colors, percent=(mode == "Share %")))
        with st.expander("View data table"):
            table = matrix.loc[:, matrix.sum() > 0].copy()
            table["Total"] = table.sum(axis=1)
            table.index = table.index.strftime("%b %Y")
            st.dataframe(table, width="stretch")

# --------------------------------------------------------------------------- #
# TREND + CATEGORY DISTRIBUTION
# --------------------------------------------------------------------------- #
ui.section("Trend & category mix", "Is issue volume going up or down, and what is it made of?", "📈", t.TEAL_SOFT)
summary = m.category_summary(created, closed, category_order)
left, right = st.columns([3, 2], gap="medium")
with left, st.container(key="card_trend"):
    ui.card_title("Total issues created per month", "Dashed line = linear trend over the period")
    if created.empty:
        ui.empty_state("No issues created in the selected period.", "", "📉")
    else:
        all_months = m.month_index(base["created_at"].min().date(), filters.end)
        direction, change = m.trend_direction(m.monthly_counts(base, "created_month", all_months))
        if change is not None:
            style = {"increasing": (t.RED, t.RED_SOFT, "📈"), "decreasing": (t.GREEN, t.GREEN_SOFT, "📉"),
                     "stable": (t.TEXT_MUTED, "#f1f4f8", "➖")}[direction]
            ui.insight(f"Volume is {direction}: last 3 complete months {change:+.0%} vs the 3 before", *style)
        _chart(charts.volume_trend_chart(created_by_month, m.linear_trend(created_by_month)))
with right, st.container(key="card_dist"):
    ui.card_title("Issue category distribution", "Share of issues created in the period")
    if created.empty:
        ui.empty_state("Nothing to break down yet.", "", "🧩")
    else:
        _chart(charts.category_distribution_chart(summary, colors))

# --------------------------------------------------------------------------- #
# OPEN / CLOSED
# --------------------------------------------------------------------------- #
ui.section("Open vs closed", "How fast the team closes what comes in.", "⚖️", t.ORANGE_SOFT)
left, right = st.columns([2, 1], gap="medium")
with left, st.container(key="card_oc"):
    ui.card_title("Opened vs closed per month", "Orange = issues opened, green = issues closed")
    if created.empty and closed.empty:
        ui.empty_state("No issue was opened or closed in this period.", "", "📭")
    else:
        _chart(charts.opened_vs_closed_chart(created_by_month, closed_by_month))
with right, st.container(key="card_donut"):
    ui.card_title("Current status", "All issues matching the filters")
    if kpis.open + kpis.closed == 0:
        ui.empty_state("No issues match the filters.", "", "🔍")
    else:
        _chart(charts.state_donut(kpis.open, kpis.closed))
with st.container(key="card_backlog"):
    ui.card_title("Open backlog at the end of each month", "Rising = more issues arriving than being closed")
    backlog = m.monthly_open_backlog(base, months)
    if backlog.sum() == 0:
        ui.empty_state("No open backlog in this period. 🎉", "", "✅")
    else:
        _chart(charts.backlog_chart(backlog))

# --------------------------------------------------------------------------- #
# DEEPER ANALYSIS (resolution time + team)
# --------------------------------------------------------------------------- #
ui.section("Resolution time & workload", "Issues closed in the selected period.", "⏱️", t.PURPLE_SOFT)
with st.container(key="card_deep"):
    tab_res, tab_team = st.tabs(["⏱️ Resolution time", "👥 Team workload"])
    with tab_res:
        res_cat = m.resolution_by_category(closed, category_order)
        if res_cat.empty:
            ui.empty_state("No closed issues with a resolution time in this period.", "", "⏳")
        else:
            res = closed["resolution_days"].dropna()
            c = st.columns(4)
            c[0].metric("Average", f"{_fmt_days(res.mean())} d")
            c[1].metric("Median", f"{_fmt_days(res.median())} d")
            c[2].metric("90th percentile", f"{_fmt_days(res.quantile(0.9))} d",
                        help="90% of issues were closed faster than this.")
            c[3].metric("Closed issues measured", f"{len(res):,}")
            a, b = st.columns(2)
            with a:
                ui.card_title("Median resolution time by category")
                _chart(charts.resolution_by_category_chart(res_cat, colors))
            with b:
                ui.card_title("Resolution time by closing month")
                _chart(charts.resolution_by_month_chart(m.resolution_by_month(closed, months)))
    with tab_team:
        workload = m.assignee_workload(base, closed)
        if workload.empty:
            ui.empty_state("No assigned work to show.", "", "👥")
        else:
            st.caption("Open issues per assignee right now and issues they closed in the period (top 15). "
                       "Issues with several assignees count for each of them.")
            _chart(charts.workload_chart(workload))

# --------------------------------------------------------------------------- #
# ISSUE DETAILS
# --------------------------------------------------------------------------- #
ui.section("Issue details", "Every issue matching the filters. Click a column to sort; the link opens GitLab.",
           "🗂️", t.BLUE_SOFT)
with st.container(key="card_table"):
    left, right = st.columns([3, 2])
    with left:
        scope = st.segmented_control("Show", ["Created in period", "All matching filters"],
                                     default="Created in period", key="table_scope", label_visibility="collapsed")
    with right:
        low_only = st.toggle("⚠️ Low confidence only", key="table_low",
                             help="Show only issues whose category is uncertain, to check them. Fix a wrong one "
                                  "with config/overrides.toml or a GitLab label category::<name>.")
    rows = created if scope != "All matching filters" else base
    if low_only:
        rows = rows[rows["category_confidence"] == LOW]
    if rows.empty:
        ui.empty_state()
    else:
        view = pd.DataFrame({
            "ID": rows["iid"],
            "Title": rows["title"],
            "Category": rows["category"],
            "Confidence": rows["category_confidence"].map(t.CONFIDENCE_BADGES).fillna("")
            + "  " + rows["category_confidence_pct"].astype(str) + "%",
            "Why this category": rows["category_reason"],
            "State": rows["state"].map(t.STATE_BADGES).fillna(rows["state"]),
            "Created": rows["created_at"],
            # pre-formatted as text: recent Streamlit versions ignore Styler formats on empty dates
            "Closed": rows["closed_at"].dt.strftime("%Y-%m-%d").fillna("—"),
            "Assignee": rows["assignee"],
            "Labels": rows["labels_text"].replace("", "—"),
            "Resolution (days)": rows["resolution_days"].map(lambda v: "—" if pd.isna(v) else f"{v:.1f} d"),
            "GitLab": rows["web_url"],
        })

        def _cat_style(value: str) -> str:
            c = colors.get(value, t.NEUTRAL)
            return f"background-color: {t.tint(c, 0.16)}; color: {t.TEXT}; font-weight: 600; border-left: 4px solid {c}"

        def _state_style(value: str) -> str:
            c = t.GREEN if "Closed" in value else t.ORANGE if "Open" in value else t.NEUTRAL
            return f"color: {c}; font-weight: 600"

        styled = (
            view.style.map(_cat_style, subset=["Category"]).map(_state_style, subset=["State"])
        )
        st.caption(f"{len(view):,} issue(s)")
        st.dataframe(
            styled, hide_index=True, width="stretch", height=min(560, 40 + 35 * len(view)),
            column_config={
                "ID": st.column_config.NumberColumn("ID", format="#%d", width="small"),
                "Title": st.column_config.TextColumn("Title", width="medium"),
                "Why this category": st.column_config.TextColumn("Why this category", width="medium"),
                "Created": st.column_config.DatetimeColumn("Created", format="YYYY-MM-DD"),
                "Resolution (days)": "Resolution",
                "GitLab": st.column_config.LinkColumn("GitLab", display_text="Open ↗", width="small"),
            },
        )
        st.download_button(
            "⬇️ Download as CSV", view.to_csv(index=False).encode("utf-8"),
            file_name=f"sparrow_issues_{filters.start:%Y%m%d}_{filters.end:%Y%m%d}.csv", mime="text/csv",
        )

# --------------------------------------------------------------------------- #
# CLASSIFICATION DETAILS (admin / debug)
# --------------------------------------------------------------------------- #
st.write("")
with st.expander("🔎 Classification details — validate and improve how issues are categorised"):
    conf = m.confidence_breakdown(df)
    total = len(df)
    c = st.columns(4)
    c[0].metric("Issues classified", f"{total:,} / {total:,}", help="Every issue gets a real category.")
    c[1].metric("High or manual confidence", f"{(conf.get('High', 0) + conf.get('Manual', 0)) / total:.0%}")
    c[2].metric("Low confidence (to check)", f"{conf.get('Low', 0):,}")
    c[3].metric("Categories in use", f"{df['category'].nunique():,}")
    st.caption("Confidence — **Manual**: forced by `config/overrides.toml` or a `category::` label · **High**: "
               "strong, unambiguous evidence (e.g. label + title) · **Medium**: clear title or template evidence · "
               "**Low**: weak or ambiguous evidence, or chosen from similar issues: worth a check.")
    _chart(charts.confidence_bar(conf))

    tab_issues, tab_ba, tab_sample, tab_patterns, tab_labels, tab_quality = st.tabs(
        ["Per-issue details", "Before / after", "Random sample (30)", "Recurring title patterns", "GitLab labels",
         "Data quality"])
    with tab_issues:
        a, b, q = st.columns([2, 2, 3])
        f_cat = a.multiselect("Category", category_order, key="dbg_cat", placeholder="All categories")
        f_conf = b.multiselect("Confidence", CONFIDENCE_ORDER, key="dbg_conf", placeholder="All levels")
        f_q = q.text_input("Search title", key="dbg_q", placeholder="Filter by title")
        dbg = df
        if f_cat:
            dbg = dbg[dbg["category"].isin(f_cat)]
        if f_conf:
            dbg = dbg[dbg["category_confidence"].isin(f_conf)]
        dbg = m.search_issues(dbg, f_q)
        st.dataframe(
            pd.DataFrame({
                "ID": dbg["iid"], "Issue title": dbg["title"], "GitLab labels": dbg["labels_text"].replace("", "—"),
                "Detected category": dbg["category"],
                "Confidence": dbg["category_confidence"].map(t.CONFIDENCE_BADGES),
                "Score": dbg["category_confidence_pct"],
                "Classification reason": dbg["category_reason"], "Signal": dbg["category_source"],
                "Title pattern": dbg["title_template"],
            }),
            hide_index=True, width="stretch", height=min(480, 40 + 35 * max(len(dbg), 1)),
            column_config={"ID": st.column_config.NumberColumn(format="#%d", width="small"),
                           "Score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100,
                                                                    format="%d"),
                           "Issue title": st.column_config.TextColumn(width="large")},
        )
    with tab_ba:
        before = _legacy_categories(snapshot, snapshot.fetched_at)
        if before is None:
            st.info("The v1 engine files were removed, so the “before” column is empty.")
        st.caption("**Before** = the v1 rules (labels and a few title patterns, with an “Others” bucket). "
                   "**After** = the current rules, overrides and similar-issue matching. All issues, no filter.")
        ba = before_after(before, df["category"], category_order)
        st.dataframe(
            ba, hide_index=True, width="stretch",
            column_config={"Share after": st.column_config.ProgressColumn("Share after", min_value=0, max_value=1,
                                                                          format="percent"),
                           "Change": st.column_config.NumberColumn(format="%+d")},
        )
    with tab_sample:
        st.caption("30 issues drawn at random, to judge the quality of the classification by eye. "
                   "Draw another sample to check more.")
        seed = st.session_state.setdefault("dbg_seed", 0)
        if st.button("🎲 Draw another sample", key="dbg_redraw"):
            st.session_state["dbg_seed"] = seed = seed + 1
        smp = random_sample(df, 30, seed)
        st.dataframe(
            pd.DataFrame({
                "ID": smp["iid"], "Issue title": smp["title"], "Category": smp["category"],
                "Confidence": smp["category_confidence"].map(t.CONFIDENCE_BADGES),
                "Score": smp["category_confidence_pct"], "Why": smp["category_reason"],
                "GitLab": smp["web_url"],
            }),
            hide_index=True, width="stretch", height=40 + 35 * len(smp),
            column_config={"ID": st.column_config.NumberColumn(format="#%d", width="small"),
                           "GitLab": st.column_config.LinkColumn(display_text="Open ↗", width="small")},
        )
    with tab_patterns:
        st.caption("Titles grouped by their leading meaningful words, once names, e-mails, IDs, dates and numbers "
                   "are removed. Groups of low-confidence issues are good candidates for a new keyword in "
                   f"`{settings.categories_file.name}`.")
        only_low = st.toggle("Only low-confidence issues", value=True, key="dbg_pat_low")
        src = df[df["category_confidence"] == LOW] if only_low else df
        patterns = discover_patterns(src["title"].tolist(), src["category"].tolist(), min_size=2,
                                     vocabulary=classifier.vocabulary)
        if not patterns:
            ui.empty_state("No recurring title pattern found.",
                           "Patterns appear once at least 2 issues share the same leading words.", "🧩")
        else:
            st.dataframe(
                pd.DataFrame([{
                    "Pattern (key words)": p.key, "Issues": p.count, "Typical shape": p.example_template,
                    "Current categories": ", ".join(f"{k} ({v})" for k, v in p.categories.items()),
                    "Examples": " | ".join(p.examples),
                } for p in patterns]),
                hide_index=True, width="stretch",
            )
    with tab_labels:
        usage = label_usage(df, classifier)
        if usage.empty:
            ui.empty_state("No issue in this project carries a GitLab label.",
                           "Classification therefore relies on titles and descriptions. Adding labels such as "
                           "“category::Data In” forces a category.", "🔖")
        else:
            st.caption("Unmapped labels first. Add relevant ones to `labels` or `label_keywords` in the rules file.")
            st.dataframe(usage, hide_index=True, width="stretch")
    with tab_quality:
        notes = data_quality_notes(df)
        for note in notes or ["No data quality issue detected."]:
            st.markdown(f"- {note}")
        st.markdown(f"Rules file: `{settings.categories_file}` · manual overrides: `{overrides_file}` "
                    f"({len(classifier.overrides)} issue(s))")
