"""Data cleaning: turn raw GitLab issue JSON into a tidy, classified pandas DataFrame."""

from __future__ import annotations

from typing import Any, Iterable

import pandas as pd

from .classifier import Classification, ClassifierConfig, title_template

UNASSIGNED = "Unassigned"
NO_MILESTONE = "No milestone"
UNKNOWN = "Unknown"

ISSUE_COLUMNS = [
    "id", "iid", "title", "description", "state", "category", "category_source",
    "category_confidence", "category_confidence_pct", "category_reason", "title_template",
    "created_at", "updated_at", "closed_at", "due_date", "created_month", "closed_month",
    "resolution_days", "labels", "labels_text", "assignees", "assignee", "author",
    "closed_by", "milestone", "web_url", "issue_type", "confidential", "user_notes_count",
    "upvotes", "weight", "time_estimate_h", "time_spent_h",
]


def _user_name(user: dict[str, Any] | None) -> str | None:
    if not user:
        return None
    return user.get("name") or user.get("username")


def _issue_to_row(issue: dict[str, Any], result: Classification, vocabulary: frozenset[str]) -> dict[str, Any]:
    labels = [str(lbl) for lbl in (issue.get("labels") or [])]
    title = issue.get("title") or ""

    assignees = [n for n in (_user_name(a) for a in (issue.get("assignees") or [])) if n]
    if not assignees and issue.get("assignee"):
        single = _user_name(issue["assignee"])
        assignees = [single] if single else []

    milestone = (issue.get("milestone") or {}).get("title")
    time_stats = issue.get("time_stats") or {}

    return {
        "id": issue.get("id"),
        "iid": issue.get("iid"),
        "title": title,
        "description": issue.get("description") or "",
        "state": issue.get("state") or UNKNOWN,
        "category": result.category,
        "category_source": result.source,
        "category_confidence": result.confidence,
        "category_confidence_pct": result.confidence_pct,
        "category_reason": result.reason,
        "title_template": title_template(title, vocabulary),
        "created_at": issue.get("created_at"),
        "updated_at": issue.get("updated_at"),
        "closed_at": issue.get("closed_at"),
        "due_date": issue.get("due_date"),
        "labels": labels,
        "labels_text": ", ".join(labels),
        "assignees": assignees,
        "assignee": ", ".join(assignees) if assignees else UNASSIGNED,
        "author": _user_name(issue.get("author")) or UNKNOWN,
        "closed_by": _user_name(issue.get("closed_by")),
        "milestone": milestone or NO_MILESTONE,
        "web_url": issue.get("web_url"),
        "issue_type": issue.get("issue_type") or issue.get("type"),
        "confidential": bool(issue.get("confidential", False)),
        "user_notes_count": issue.get("user_notes_count"),
        "upvotes": issue.get("upvotes"),
        "weight": issue.get("weight"),
        "time_estimate_h": (time_stats.get("time_estimate") or 0) / 3600 or None,
        "time_spent_h": (time_stats.get("total_time_spent") or 0) / 3600 or None,
    }


def _to_local(series: pd.Series, tz: str) -> pd.Series:
    """Parse ISO timestamps, convert to the dashboard timezone, drop tz info."""
    parsed = pd.to_datetime(series, errors="coerce", utc=True)
    try:
        parsed = parsed.dt.tz_convert(tz)
    except Exception:  # unknown timezone name -> stay in UTC
        pass
    return parsed.dt.tz_localize(None)


def build_issues_frame(
    issues: Iterable[dict[str, Any]], classifier: ClassifierConfig, tz: str = "UTC"
) -> pd.DataFrame:
    issues = [i for i in issues if isinstance(i, dict)]
    results = classifier.classify_many(issues)
    rows = [_issue_to_row(i, r, classifier.vocabulary) for i, r in zip(issues, results)]
    if not rows:
        return pd.DataFrame(columns=ISSUE_COLUMNS)

    df = pd.DataFrame(rows)
    for col in ("created_at", "updated_at", "closed_at"):
        df[col] = _to_local(df[col], tz)
    df["due_date"] = pd.to_datetime(df["due_date"], errors="coerce")

    # Closed issues without a closed date stay closed, but we never invent a date.
    # Open issues must not carry a closed date (e.g. after being re-opened).
    df.loc[df["state"] != "closed", "closed_at"] = pd.NaT

    df["created_month"] = df["created_at"].dt.to_period("M").dt.to_timestamp()
    df["closed_month"] = df["closed_at"].dt.to_period("M").dt.to_timestamp()

    resolution = (df["closed_at"] - df["created_at"]).dt.total_seconds() / 86400
    # Negative durations are data anomalies; treat them as unknown.
    df["resolution_days"] = resolution.where(resolution >= 0)

    df = df.sort_values("created_at", ascending=False, na_position="last").reset_index(drop=True)
    return df[ISSUE_COLUMNS]


def data_quality_notes(df: pd.DataFrame) -> list[str]:
    """Human-readable notes about missing or odd data."""
    notes: list[str] = []
    if df.empty:
        return notes
    missing_created = int(df["created_at"].isna().sum())
    if missing_created:
        notes.append(f"{missing_created} issue(s) have no creation date and are excluded from monthly charts.")
    closed_no_date = int(((df["state"] == "closed") & df["closed_at"].isna()).sum())
    if closed_no_date:
        notes.append(
            f"{closed_no_date} closed issue(s) have no closing date: they count as closed but "
            "are excluded from 'closed per month' and resolution time."
        )
    no_labels = int((df["labels"].str.len() == 0).sum())
    if no_labels:
        notes.append(f"{no_labels} issue(s) have no labels.")
    return notes


def label_usage(df: pd.DataFrame, categories: ClassifierConfig) -> pd.DataFrame:
    """Every label seen on issues, how often, and whether it maps to a category."""
    if df.empty:
        return pd.DataFrame(columns=["label", "issues", "mapped"])
    exploded = df[["id", "labels"]].explode("labels").dropna(subset=["labels"])
    if exploded.empty:
        return pd.DataFrame(columns=["label", "issues", "mapped"])
    usage = exploded.groupby("labels")["id"].nunique().rename("issues").reset_index()
    usage = usage.rename(columns={"labels": "label"})
    usage["mapped"] = usage["label"].map(categories.is_mapped_label)
    return usage.sort_values(["mapped", "issues"], ascending=[True, False]).reset_index(drop=True)
