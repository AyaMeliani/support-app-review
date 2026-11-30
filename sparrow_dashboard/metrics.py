"""Analytics: filtering and metric calculations. Pure pandas, no Streamlit, easy to test.

Date semantics used throughout the dashboard:

* "Created in period" -> ``created_at`` falls in the selected date range.
* "Closed in period"  -> ``closed_at`` falls in the selected date range
  (regardless of when the issue was created).
* Snapshot KPIs (total/open/closed) ignore the date range but respect every
  other filter.
* Resolution time is measured on issues *closed* in the period.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd

STATE_ALL = "All"
STATE_OPENED = "Opened"
STATE_CLOSED = "Closed"


@dataclass
class Filters:
    start: date
    end: date
    state: str = STATE_ALL
    categories: list[str] = field(default_factory=list)
    assignees: list[str] = field(default_factory=list)
    authors: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    milestones: list[str] = field(default_factory=list)
    search: str = ""

    @property
    def start_ts(self) -> pd.Timestamp:
        return pd.Timestamp(self.start)

    @property
    def end_exclusive_ts(self) -> pd.Timestamp:
        return pd.Timestamp(self.end) + pd.Timedelta(days=1)


# --------------------------------------------------------------------------- #
# Filtering
# --------------------------------------------------------------------------- #
def _any_overlap(series_of_lists: pd.Series, wanted: list[str]) -> pd.Series:
    wanted_set = set(wanted)
    return series_of_lists.map(lambda values: bool(wanted_set.intersection(values or [])))


def apply_attribute_filters(df: pd.DataFrame, f: Filters) -> pd.DataFrame:
    """Every filter except the date range."""
    if df.empty:
        return df
    mask = pd.Series(True, index=df.index)
    if f.state == STATE_OPENED:
        mask &= df["state"] == "opened"
    elif f.state == STATE_CLOSED:
        mask &= df["state"] == "closed"
    if f.categories:
        mask &= df["category"].isin(f.categories)
    if f.assignees:
        from .processing import UNASSIGNED

        assignee_lists = df["assignees"].map(lambda a: a if a else [UNASSIGNED])
        mask &= _any_overlap(assignee_lists, f.assignees)
    if f.authors:
        mask &= df["author"].isin(f.authors)
    if f.labels:
        mask &= _any_overlap(df["labels"], f.labels)
    if f.milestones:
        mask &= df["milestone"].isin(f.milestones)
    df = df[mask]
    return search_issues(df, f.search) if f.search else df


def created_between(df: pd.DataFrame, start: pd.Timestamp, end_excl: pd.Timestamp) -> pd.DataFrame:
    return df[(df["created_at"] >= start) & (df["created_at"] < end_excl)]


def closed_between(df: pd.DataFrame, start: pd.Timestamp, end_excl: pd.Timestamp) -> pd.DataFrame:
    return df[(df["closed_at"] >= start) & (df["closed_at"] < end_excl)]


def search_issues(df: pd.DataFrame, query: str) -> pd.DataFrame:
    """Match on title (case-insensitive) or issue IID/ID (``123`` or ``#123``)."""
    query = (query or "").strip()
    if not query or df.empty:
        return df
    as_id = query.lstrip("#")
    mask = df["title"].str.contains(query, case=False, na=False, regex=False)
    if as_id.isdigit():
        mask |= (df["iid"].astype("Int64") == int(as_id)) | (df["id"].astype("Int64") == int(as_id))
    return df[mask]


# --------------------------------------------------------------------------- #
# Time helpers
# --------------------------------------------------------------------------- #
def month_index(start: date, end: date) -> pd.DatetimeIndex:
    return pd.date_range(
        pd.Timestamp(start).to_period("M").to_timestamp(),
        pd.Timestamp(end).to_period("M").to_timestamp(),
        freq="MS",
    )


def previous_period(start: date, end: date) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Same-length window immediately before ``[start, end]``."""
    length = (end - start) + timedelta(days=1)
    prev_end_excl = pd.Timestamp(start)
    return prev_end_excl - pd.Timedelta(length), prev_end_excl


# --------------------------------------------------------------------------- #
# KPIs
# --------------------------------------------------------------------------- #
STALE_DAYS = 30


@dataclass
class Kpis:
    total: int                      # all issues matching the filters, any date
    open: int                       # open right now
    closed: int                     # closed right now
    created_in_period: int
    closed_in_period: int
    created_prev_period: int
    closed_prev_period: int
    open_at_period_start: int       # backlog when the selected period started
    this_month: int                 # created since the 1st of the current month
    last_month_same_days: int       # created in the same number of days last month
    avg_created_per_month: float
    avg_resolution_days: float | None
    median_resolution_days: float | None
    prev_avg_resolution_days: float | None
    resolved_sample: int
    months_in_period: int
    stale_open: int                 # open for more than STALE_DAYS days
    unassigned_open: int
    prev_period_covered: bool = True   # the data reaches back to the previous period's start
    period_start_covered: bool = True  # the data reaches back to the selected period's start


def open_at(base: pd.DataFrame, moment: pd.Timestamp) -> int:
    """Issues that were open at ``moment`` (created before, not yet closed)."""
    if base.empty:
        return 0
    effective_close = base["closed_at"].where(
        base["closed_at"].notna() | (base["state"] != "closed"), base["updated_at"]
    )
    return int(((base["created_at"] < moment) & (effective_close.isna() | (effective_close >= moment))).sum())


def compute_kpis(base: pd.DataFrame, f: Filters, now: pd.Timestamp | None = None,
                 data_start: pd.Timestamp | None = None) -> Kpis:
    """``data_start`` = earliest creation date fetched from GitLab. Comparisons with
    windows that start before it would be biased, so they are flagged as not covered."""
    now = now if now is not None else pd.Timestamp.now()
    created = created_between(base, f.start_ts, f.end_exclusive_ts)
    closed = closed_between(base, f.start_ts, f.end_exclusive_ts)
    prev_start, prev_end = previous_period(f.start, f.end)
    prev_closed = closed_between(base, prev_start, prev_end)
    n_months = max(len(month_index(f.start, f.end)), 1)
    res = closed["resolution_days"].dropna()
    prev_res = prev_closed["resolution_days"].dropna()

    month_start = now.normalize().replace(day=1)
    elapsed = now - month_start
    last_month_start = month_start - pd.DateOffset(months=1)
    is_open = base["state"] == "opened"
    age_days = (now - base["created_at"]).dt.total_seconds() / 86400
    return Kpis(
        total=len(base),
        open=int(is_open.sum()),
        closed=int((base["state"] == "closed").sum()),
        created_in_period=len(created),
        closed_in_period=len(closed),
        created_prev_period=len(created_between(base, prev_start, prev_end)),
        closed_prev_period=len(prev_closed),
        open_at_period_start=open_at(base, f.start_ts),
        this_month=len(created_between(base, month_start, now + pd.Timedelta(seconds=1))),
        last_month_same_days=len(created_between(base, last_month_start, last_month_start + elapsed)),
        avg_created_per_month=len(created) / n_months,
        avg_resolution_days=float(res.mean()) if len(res) else None,
        median_resolution_days=float(res.median()) if len(res) else None,
        prev_avg_resolution_days=float(prev_res.mean()) if len(prev_res) else None,
        resolved_sample=len(res),
        months_in_period=n_months,
        stale_open=int((is_open & (age_days > STALE_DAYS)).sum()),
        unassigned_open=int((is_open & (base["assignees"].map(len) == 0)).sum()),
        prev_period_covered=data_start is None or pd.isna(data_start) or data_start <= prev_start,
        period_start_covered=data_start is None or pd.isna(data_start) or data_start <= f.start_ts,
    )


def pct_change(current: float | None, previous: float | None) -> float | None:
    """Relative change, or ``None`` when it cannot be computed honestly."""
    if current is None or previous is None or pd.isna(current) or pd.isna(previous) or previous == 0:
        return None
    return (current - previous) / previous


def linear_trend(series: pd.Series) -> pd.Series | None:
    """Least-squares straight line through a monthly series (needs >= 3 points)."""
    if len(series) < 3 or series.sum() == 0:
        return None
    x = np.arange(len(series))
    slope, intercept = np.polyfit(x, series.to_numpy(dtype=float), 1)
    return pd.Series(np.clip(intercept + slope * x, 0, None), index=series.index)


# --------------------------------------------------------------------------- #
# Monthly aggregates
# --------------------------------------------------------------------------- #
def monthly_counts(df: pd.DataFrame, month_col: str, months: pd.DatetimeIndex) -> pd.Series:
    if df.empty:
        return pd.Series(0, index=months, dtype=int)
    return df.groupby(month_col).size().reindex(months, fill_value=0).astype(int)


def monthly_by_category(
    df: pd.DataFrame, months: pd.DatetimeIndex, order: list[str]
) -> pd.DataFrame:
    """Months x categories matrix of created issues (zeros filled)."""
    if df.empty:
        return pd.DataFrame(0, index=months, columns=order)
    table = pd.crosstab(df["created_month"], df["category"])
    return table.reindex(index=months, columns=order, fill_value=0).fillna(0).astype(int)


def monthly_open_backlog(base: pd.DataFrame, months: pd.DatetimeIndex) -> pd.Series:
    """Number of open issues at the end of each month.

    Closed issues lacking ``closed_at`` fall back to ``updated_at`` here so the
    backlog does not drift upwards forever.
    """
    if base.empty or len(months) == 0:
        return pd.Series(0, index=months, dtype=int)
    created = base["created_at"].to_numpy()
    effective_close = base["closed_at"].where(
        base["closed_at"].notna() | (base["state"] != "closed"), base["updated_at"]
    ).to_numpy()
    values = []
    for m in months:
        month_end = np.datetime64(m + pd.offsets.MonthBegin(1))
        was_created = created < month_end
        still_open = pd.isna(effective_close) | (effective_close >= month_end)
        values.append(int((was_created & still_open).sum()))
    return pd.Series(values, index=months, dtype=int)


def trend_direction(series: pd.Series, window: int = 3) -> tuple[str, float | None]:
    """Compare the last ``window`` complete months with the previous ``window``."""
    today_month = pd.Timestamp.today().to_period("M").to_timestamp()
    complete = series[series.index < today_month]
    if len(complete) < 2 * window:
        return "not enough history", None
    recent = complete.iloc[-window:].mean()
    before = complete.iloc[-2 * window : -window].mean()
    if before == 0:
        return "not enough history", None
    change = (recent - before) / before
    if abs(change) < 0.05:
        return "stable", change
    return ("increasing" if change > 0 else "decreasing"), change


# --------------------------------------------------------------------------- #
# Category analysis
# --------------------------------------------------------------------------- #
def category_summary(created: pd.DataFrame, closed: pd.DataFrame, order: list[str]) -> pd.DataFrame:
    """Per category: issues created in the period, share, still open, resolution times."""
    if created.empty:
        counts = pd.Series(dtype=int)
    else:
        counts = created["category"].value_counts()
    res = closed.groupby("category")["resolution_days"] if not closed.empty else None
    rows = []
    total = int(counts.sum()) if len(counts) else 0
    for cat in order:
        n = int(counts.get(cat, 0))
        cat_created = created[created["category"] == cat] if not created.empty else created
        rows.append(
            {
                "Type": cat,
                "Issues": n,
                "Share": n / total if total else 0.0,
                "Still open": int((cat_created["state"] == "opened").sum()) if n else 0,
                "Median resolution (days)": (
                    res.median().get(cat) if res is not None else np.nan
                ),
                "Avg resolution (days)": res.mean().get(cat) if res is not None else np.nan,
            }
        )
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- #
# Resolution time
# --------------------------------------------------------------------------- #
def resolution_by_category(closed: pd.DataFrame, order: list[str]) -> pd.DataFrame:
    data = closed.dropna(subset=["resolution_days"])
    if data.empty:
        return pd.DataFrame(columns=["category", "mean", "median", "count"])
    out = data.groupby("category")["resolution_days"].agg(["mean", "median", "count"])
    out = out.reindex([c for c in order if c in out.index]).reset_index()
    return out.rename(columns={"index": "category"})


def resolution_by_month(closed: pd.DataFrame, months: pd.DatetimeIndex) -> pd.DataFrame:
    data = closed.dropna(subset=["resolution_days", "closed_month"])
    if data.empty:
        return pd.DataFrame(index=months, columns=["mean", "median", "count"], dtype=float)
    out = data.groupby("closed_month")["resolution_days"].agg(["mean", "median", "count"])
    return out.reindex(months)


# --------------------------------------------------------------------------- #
# Workload
# --------------------------------------------------------------------------- #
def assignee_workload(
    base: pd.DataFrame, closed_in_period: pd.DataFrame, top_n: int = 15
) -> pd.DataFrame:
    """Open issues (now) and issues closed in period, per assignee."""
    from .processing import UNASSIGNED

    def explode(frame: pd.DataFrame) -> pd.Series:
        if frame.empty:
            return pd.Series(dtype=object)
        lists = frame["assignees"].map(lambda a: a if a else [UNASSIGNED])
        return lists.explode()

    open_counts = explode(base[base["state"] == "opened"]).value_counts()
    closed_counts = explode(closed_in_period).value_counts()
    out = pd.DataFrame({"Open now": open_counts, "Closed in period": closed_counts}).fillna(0).astype(int)
    if out.empty:
        return out
    out["Total"] = out.sum(axis=1)
    return out.sort_values("Total", ascending=False).head(top_n)


# --------------------------------------------------------------------------- #
# Classification quality
# --------------------------------------------------------------------------- #
def confidence_breakdown(df: pd.DataFrame) -> pd.Series:
    from .classifier import CONFIDENCE_ORDER

    if df.empty:
        return pd.Series(0, index=CONFIDENCE_ORDER, dtype=int)
    return df["category_confidence"].value_counts().reindex(CONFIDENCE_ORDER, fill_value=0).astype(int)
