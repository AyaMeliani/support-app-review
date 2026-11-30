from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest
import requests

from sparrow_dashboard import metrics as m
from sparrow_dashboard.classifier import Category, ClassifierConfig, discover_patterns, title_template
from sparrow_dashboard.theme import CATEGORY_COLORS, OTHERS_COLOR
from sparrow_dashboard.config import DEFAULT_CATEGORIES_FILE, Settings, _split_project_reference
from sparrow_dashboard.demo import demo_snapshot
from sparrow_dashboard.gitlab_client import (
    GitLabAuthError, GitLabClient, GitLabNotFoundError,
)
from sparrow_dashboard.processing import build_issues_frame


# --------------------------------------------------------------------------- #
# Classification
# --------------------------------------------------------------------------- #
@pytest.fixture
def config() -> ClassifierConfig:
    return ClassifierConfig(
        categories=[
            Category("Technical Issue", labels=("bug",), signatures=(("PROBLEM",),), priority=25),
            Category("Add User To Project", label_keywords=(("user", "project"),),
                     signatures=(("ADD", "USER", "PROJECT"), ("ADD", "PROJECT"))),
            Category("Data In", labels=("import",), signatures=(("IMPORT",),)),
        ],
        concepts={"PROBLEM": ("error", "not working"), "ADD": ("add", "grant"), "USER": ("user",),
                  "PROJECT": ("project", "workspace"), "IMPORT": ("import", "upload")},
        default_category="Others",
        scoped_label_prefix="Type",
    )


@pytest.fixture
def rules() -> ClassifierConfig:
    return ClassifierConfig.from_file(DEFAULT_CATEGORIES_FILE)


def test_label_match_is_tolerant_and_high_confidence(config):
    r = config.classify(["technical-issue"])
    assert (r.category, r.confidence, r.source) == ("Technical Issue", "High", "label")
    assert config.classify(["DATA_IN"]).category == "Data In"


def test_first_configured_category_wins_with_several_labels(config):
    assert config.classify(["import", "bug"]).category == "Technical Issue"


def test_labels_beat_title(config):
    r = config.classify(["bug"], "Add user John to project X")
    assert r.category == "Technical Issue" and r.confidence == "High"


def test_fuzzy_label_keywords(config):
    r = config.classify(["project-user"], "something")
    assert (r.category, r.confidence) == ("Add User To Project", "Medium")
    r = config.classify(["project-user"], "Add Ahmed to project Z")
    assert (r.category, r.confidence) == ("Add User To Project", "High")


def test_unknown_labels_go_to_default(config):
    r = config.classify(["priority::high"])
    assert (r.category, r.source, r.confidence) == ("Others", "default", "None")
    assert config.classify([]).category == "Others"


def test_scoped_label_creates_category(config):
    assert config.classify(["Type::Billing"]).category == "Billing"


def test_title_patterns_ignore_entities(config):
    titles = ["Add user John to project X", "Add user Sarah to project Y", "Grant user Ahmed access to workspace Z-12"]
    for title in titles:
        r = config.classify([], title)
        assert (r.category, r.confidence) == ("Add User To Project", "Medium"), title


def test_problem_priority_beats_request(config):
    assert config.classify([], "Error when adding user to project").category == "Technical Issue"


@pytest.mark.parametrize("title, expected", [
    ("Add user John to project X", "Add User To Project"),
    ("Ajouter Ahmed au projet Atlas", "Add User To Project"),
    ("Create project ABC", "Create New Project"),
    ("Create project TEST", "Create New Project"),
    ("New user request for jane.doe@corp.com", "Create New User"),
    ("Create account for Ahmed", "Create New User"),
    ("Add new user to project Orion", "Add User To Project"),
    ("Please add Alice Martin to Atlas", "Add User To Project"),
    ("Onboarding new employee Bob", "Create New User"),
    ("Import data from CSV", "Data In"),
    ("Upload data for Q3", "Data In"),
    ("Data in - sales 2024-05-01", "Data In"),
    ("Export data to Excel", "Data Out"),
    ("Extract data for audit", "Data Out"),
    ("Data out", "Data Out"),
    ("Login not working", "Technical Issue"),
    ("How to create a folder using python?", "Question / How-To"),
    ("oui", "Others"),
])
def test_default_rules_on_realistic_titles(rules, title, expected):
    assert rules.classify([], title).category == expected


def test_description_is_a_weak_signal(rules):
    r = rules.classify([], "Request 42", "Please export the data for the audit")
    assert (r.category, r.confidence) == ("Data Out", "Low")


def test_similarity_pass_rescues_lookalike_titles(config):
    issues = [{"title": "Add user Ann to project Atlas reporting"},
              {"title": "Add user Bob to project Atlas reporting"},
              {"title": "Reporting user project Atlas"}]
    results = config.classify_many(issues)
    assert results[2].category == "Add User To Project" and results[2].confidence == "Low"


def test_title_template_and_patterns(rules):
    assert title_template("Add user John Doe to Project ABC-12", rules.vocabulary) == "add user <name> to project <id>"
    pats = discover_patterns(["Reset VPN for Bob", "Reset VPN for Ann", "Unique thing"], min_size=2)
    assert len(pats) == 1 and pats[0].count == 2


def test_default_categories_file_loads(rules):
    assert rules.default_category == "Others"
    assert "Data Out" in [c.name for c in rules.categories]
    colors = rules.color_map(["Others", "Data In", "Technical Issue"])
    assert colors["Others"] == OTHERS_COLOR
    assert colors["Data In"] == CATEGORY_COLORS["Data In"]
    # colour is tied to the category, not to which categories are present
    assert rules.color_map(["Data In"])["Data In"] == colors["Data In"]


def test_undefined_concept_is_reported():
    with pytest.raises(ValueError, match="UNKNOWN"):
        ClassifierConfig(categories=[Category("X", signatures=(("UNKNOWN",),))])


# --------------------------------------------------------------------------- #
# Processing & metrics
# --------------------------------------------------------------------------- #
def _issue(iid, created, closed=None, labels=(), state=None):
    return {
        "id": 1000 + iid, "iid": iid, "title": f"Issue {iid}", "labels": list(labels),
        "state": state or ("closed" if closed else "opened"),
        "created_at": created, "updated_at": closed or created, "closed_at": closed,
        "assignees": [], "author": {"name": "Ann"}, "web_url": f"https://x/{iid}",
    }


def test_resolution_time_and_missing_dates(config):
    issues = [
        _issue(1, "2025-01-10T10:00:00Z", "2025-01-12T10:00:00Z", ["bug"]),
        _issue(2, "2025-01-15T10:00:00Z"),                       # open
        _issue(3, "2025-02-01T10:00:00Z", None, state="closed"),  # closed, no date
        _issue(4, "2025-02-05T10:00:00Z", "2025-02-01T10:00:00Z"),  # negative -> NaN
    ]
    df = build_issues_frame(issues, config).set_index("iid")
    assert df.loc[1, "resolution_days"] == pytest.approx(2.0)
    assert pd.isna(df.loc[2, "resolution_days"])
    assert pd.isna(df.loc[3, "resolution_days"]) and df.loc[3, "state"] == "closed"
    assert pd.isna(df.loc[4, "resolution_days"])
    assert df.loc[1, "category"] == "Technical Issue"
    assert df.loc[2, "category"] == "Others"


def test_kpis_and_monthly_counts(config):
    issues = [
        _issue(1, "2025-01-10T10:00:00Z", "2025-02-02T10:00:00Z", ["bug"]),
        _issue(2, "2025-01-20T10:00:00Z", None, ["import"]),
        _issue(3, "2025-02-01T10:00:00Z", "2025-02-03T10:00:00Z", ["import", "bug"]),
        _issue(4, "2024-12-01T10:00:00Z", "2025-01-05T10:00:00Z"),
    ]
    df = build_issues_frame(issues, config)
    f = m.Filters(start=date(2025, 1, 1), end=date(2025, 2, 28))
    base = m.apply_attribute_filters(df, f)
    k = m.compute_kpis(base, f)
    assert (k.total, k.open, k.closed) == (4, 1, 3)
    assert k.created_in_period == 3
    assert k.closed_in_period == 3          # includes issue 4 created in December
    assert k.avg_created_per_month == 1.5

    months = m.month_index(f.start, f.end)
    created = m.created_between(base, f.start_ts, f.end_exclusive_ts)
    matrix = m.monthly_by_category(created, months, ["Technical Issue", "Data In", "Others"])
    assert matrix.sum().sum() == 3          # each issue counted once
    assert matrix.loc["2025-02-01", "Technical Issue"] == 1

    backlog = m.monthly_open_backlog(base, months)
    assert list(backlog) == [2, 1]           # end Jan: #1,#2 open; end Feb: #2


def test_filters_and_search(config):
    df = build_issues_frame(demo_snapshot(months=3).issues, config)
    f = m.Filters(start=date(2000, 1, 1), end=date.today(), state=m.STATE_OPENED, assignees=["Unassigned"])
    out = m.apply_attribute_filters(df, f)
    assert (out["state"] == "opened").all()
    assert out["assignees"].map(len).eq(0).all()
    iid = int(df.iloc[0]["iid"])
    assert m.search_issues(df, f"#{iid}")["iid"].eq(iid).any()


# --------------------------------------------------------------------------- #
# Config & GitLab client
# --------------------------------------------------------------------------- #
def test_project_url_is_split():
    assert _split_project_reference("https://gitlab.com", "https://git.acme.io/team/sparrow/-/issues") == (
        "https://git.acme.io", "team/sparrow")
    assert _split_project_reference("https://gitlab.com", "42") == ("https://gitlab.com", "42")


class _FakeResponse:
    def __init__(self, status, payload, headers=None, links=None):
        self.status_code, self._payload = status, payload
        self.headers, self.links, self.text = headers or {}, links or {}, str(payload)

    @property
    def ok(self):
        return self.status_code < 400

    def json(self):
        return self._payload


class _FakeSession(requests.Session):
    def __init__(self, responses):
        super().__init__()
        self.responses, self.calls = list(responses), []

    def get(self, url, params=None, timeout=None):  # type: ignore[override]
        self.calls.append((url, params))
        return self.responses.pop(0)


def _settings():
    return Settings(gitlab_url="https://gitlab.example.com", gitlab_token="t", project_ref="grp/sparrow")


def test_pagination_follows_link_header_and_dedupes():
    pages = [
        _FakeResponse(200, [{"id": 1}, {"id": 2}], links={"next": {"url": "https://n/2"}}),
        _FakeResponse(200, [{"id": 2}, {"id": 3}], headers={"X-Next-Page": ""}),
    ]
    session = _FakeSession(pages)
    issues = GitLabClient(_settings(), session).get_issues()
    assert sorted(i["id"] for i in issues) == [1, 2, 3]
    assert session.calls[0][0].endswith("/projects/grp%2Fsparrow/issues")
    assert session.calls[1] == ("https://n/2", None)


def test_pagination_falls_back_to_next_page_header():
    pages = [
        _FakeResponse(200, [{"id": 1}], headers={"X-Next-Page": "2"}),
        _FakeResponse(200, [{"id": 2}], headers={"X-Next-Page": ""}),
    ]
    session = _FakeSession(pages)
    assert len(GitLabClient(_settings(), session).get_issues()) == 2
    assert session.calls[1][1]["page"] == 2


@pytest.mark.parametrize("status,exc", [(401, GitLabAuthError), (404, GitLabNotFoundError)])
def test_http_errors_are_translated(status, exc):
    session = _FakeSession([_FakeResponse(status, {"message": "x"})])
    with pytest.raises(exc):
        GitLabClient(_settings(), session).get_project()


def test_kpi_deltas_flagged_when_history_is_missing(config):
    issues = [_issue(1, "2025-01-10T10:00:00Z"), _issue(2, "2025-02-10T10:00:00Z")]
    df = build_issues_frame(issues, config)
    f = m.Filters(start=date(2025, 1, 1), end=date(2025, 2, 28))
    k = m.compute_kpis(df, f, pd.Timestamp("2025-02-20"), data_start=df["created_at"].min())
    assert not k.prev_period_covered       # data starts in January: no previous period to compare with
    assert not k.period_start_covered
    k = m.compute_kpis(df, f, pd.Timestamp("2025-02-20"), data_start=pd.Timestamp("2024-01-01"))
    assert k.prev_period_covered and k.period_start_covered
    assert k.this_month == 1 and k.last_month_same_days == 1


def test_pct_change_and_trend():
    assert m.pct_change(110, 100) == pytest.approx(0.10)
    assert m.pct_change(5, 0) is None and m.pct_change(None, 3) is None
    trend = m.linear_trend(pd.Series([1, 2, 3, 4], index=pd.date_range("2025-01-01", periods=4, freq="MS")))
    assert list(trend.round(6)) == [1, 2, 3, 4]
