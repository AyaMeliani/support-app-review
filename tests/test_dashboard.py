from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest
import requests

from sparrow_dashboard import metrics as m
from sparrow_dashboard.classifier import (
    Category, ClassifierConfig, discover_patterns, load_overrides, normalize_text, split_description, title_template,
)
from sparrow_dashboard.comparison import before_after, legacy_categories, random_sample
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
            Category("Technical Issue", labels=("bug",), signatures=(("PROBLEM",),)),
            Category("Add User To Project", label_keywords=(("user", "project"),),
                     signatures=(("ADD", "USER", "PROJECT"), ("ADD", "PROJECT"))),
            Category("Data In", labels=("import",), signatures=(("IMPORT",),)),
            Category("Storage / MinIO", labels=("storage",), strong_keywords=("minio", "bucket")),
        ],
        concepts={"PROBLEM": ("error", "not working"), "ADD": ("add", "grant"), "USER": ("user",),
                  "PROJECT": ("project", "workspace"), "IMPORT": ("import", "upload")},
    )


@pytest.fixture
def rules() -> ClassifierConfig:
    return ClassifierConfig.from_file(DEFAULT_CATEGORIES_FILE)


def test_label_match_is_tolerant(config):
    r = config.classify(["technical-issue"])
    assert (r.category, r.source) == ("Technical Issue", "rules") and "label" in r.reason
    assert config.classify(["DATA_IN"]).category == "Data In"


def test_label_and_title_agreeing_give_high_confidence(config):
    r = config.classify(["bug"], "Error when opening the page")
    assert (r.category, r.confidence) == ("Technical Issue", "High")
    assert "label: 'bug'" in r.reason and "title: 'error'" in r.reason


def test_fuzzy_label_keywords(config):
    assert config.classify(["project-user"], "something").category == "Add User To Project"


def test_strong_keyword_beats_one_generic_concept(config):
    r = config.classify([], "Upload error on minio")
    assert r.category == "Storage / MinIO"
    assert "runner-up" in r.reason  # the ambiguity is visible to the reader


def test_title_patterns_ignore_entities(config):
    for title in ["Add user John to project X", "Add user Sarah to project Y", "Grant user Ahmed access to workspace Z-12"]:
        assert config.classify([], title).category == "Add User To Project", title


def test_identifiers_are_masked_but_tool_names_are_kept():
    assert normalize_text("k8s pod on S3 bucket PX-204, ticket 12345 by jane.doe@corp.com") == "k8s pod on s3 bucket ticket by"


def test_manual_overrides_win(config, tmp_path):
    f = tmp_path / "overrides.toml"
    f.write_text('[overrides]\n7 = "Data In"\n8 = "minio"\n', encoding="utf-8")
    cfg = ClassifierConfig(categories=config.categories, concepts=config.concepts, overrides=load_overrides(f))
    r = cfg.classify(["bug"], "Error everywhere", iid=7)
    assert (r.category, r.confidence, r.source) == ("Data In", "Manual", "manual override")
    assert cfg.classify([], "x", iid=8).category == "Storage / MinIO"  # a label alias works too


def test_category_label_forces_the_category(config):
    r = config.classify(["bug", "category::Data In"], "Error when adding user to project")
    assert (r.category, r.confidence) == ("Data In", "Manual")
    assert config.classify(["category::Billing"], "x").category == "Billing"  # unknown -> its own category


def test_unknown_override_category_is_reported(config):
    with pytest.raises(ValueError, match="Nope"):
        ClassifierConfig(categories=config.categories, concepts=config.concepts, overrides={3: "Nope"})


def test_every_issue_gets_a_real_category(config):
    titles = ["Import sales cube for Atlas", "Import sales cube for Orion", "Import sales cube for Helios",
              "Sales cube refresh Nova", "oui", "", "???", "Urgent !!!"]
    results = config.classify_many([{"iid": n, "title": t} for n, t in enumerate(titles)])
    assert all(r.category in config.names for r in results)
    assert not any(r.category in ("Others", "Unknown") for r in results)
    # no rule matches "refresh", but the title looks like the "import sales cube" issues
    assert (results[3].category, results[3].source) == ("Data In", "similar issues")
    assert results[3].confidence in ("Low", "Medium")  # never High: it is only a resemblance
    assert "similar to #" in results[3].reason
    assert results[5].source == "fallback" and results[5].category == "Data In"  # most frequent category


def test_issue_template_sections_are_read():
    template, free = split_description(
        "## Type de demande\n- [x] Accès MinIO\n- [ ] Grafana\n\n**Projet :** Atlas\n\n"
        "```\nimport pandas\nERROR: boom\n```\nMerci <!-- hidden -->")
    assert "Type de demande" in template and "Accès MinIO" in template and "Projet" in template
    assert "Grafana" not in template + free          # unticked option ignored
    assert "ERROR" not in free and "hidden" not in free  # code blocks and comments ignored
    assert "Merci" in free


def test_template_beats_noisy_description(rules):
    desc = "### Outil concerné\n- [x] MinIO\n- [ ] Grafana\n- [ ] Cluster\n\nLe import plante:\n```\nError\n```"
    r = rules.classify([], "Demande", desc)
    assert r.category == "Storage / MinIO" and "template: 'minio'" in r.reason


# Realistic titles written for the tests (French / English, abbreviations, typos).
@pytest.mark.parametrize("title, expected", [
    ("Add user John to project X", "Add User To Project"),
    ("Ajouter Ahmed au projet Atlas", "Add User To Project"),
    ("Please add Alice Martin to Atlas", "Add User To Project"),
    ("Rajouter jane.doe@corp.com dans le groupe Risk", "Add User To Project"),
    ("Create project ABC", "Create New Project"),
    ("Création projet PX-204", "Create New Project"),
    ("New user request for jane.doe@corp.com", "Create New User"),
    ("Nouvel arrivant : Sarah Lee", "Create New User"),
    ("Onboarding new employee Bob", "Create New User"),
    ("Import data from CSV", "Data In"),
    ("Chargement du fichier clients.xlsx", "Data In"),
    ("Data in - sales 2024-05-01", "Data In"),
    ("Export data to Excel", "Data Out"),
    ("Extraction des données risque Q3", "Data Out"),
    ("Besoin d'un export de stock.csv", "Data Out"),
    ("Login not working", "Technical Issue"),
    ("Application KO depuis ce matin", "Technical Issue"),
    ("Bug: export button broken", "Technical Issue"),
    ("Erreur lors du chargement de Orion", "Technical Issue"),
    ("Mot de passe bloqué pour David", "Access & Permissions"),
    ("Cannot login with SSO", "Access & Permissions"),
    ("Demande d'habilitation pour Chloé", "Access & Permissions"),
    ("Acess request for Bruno", "Access & Permissions"),          # typo
    ("Accès bucket MinIO Atlas", "Storage / MinIO"),
    ("Cannot list objects in S3 bucket", "Storage / MinIO"),
    ("Pod en CrashLoopBackOff sur le cluster", "Compute / Cluster"),
    ("Install pyspark library on k8s", "Compute / Cluster"),
    ("Dashboard Grafana vide", "Monitoring / Grafana"),
    ("Jupyter kernel dies in Studio", "Studio"),
    ("Token API expiré", "API"),
    ("Swagger apidoc not loading", "API"),
    ("Montage SFS impossible", "SFS"),
    ("Déploiement en STG KO", "STG"),
    ("Augmenter le quota CPU de Nova", "Quotas & Resources"),
    ("Increase memory limit for Zephyr", "Quotas & Resources"),
    ("Evolution : filtre par date", "Feature Request"),
    ("Amélioration de l'export", "Feature Request"),
    ("How to create a folder using python?", "Question / How-To"),
    ("Comment partager un fichier ?", "Question / How-To"),
])
def test_default_rules_on_realistic_titles(rules, title, expected):
    r = rules.classify([], title)
    assert r is not None and r.category == expected, (title, r)


def test_description_is_a_weak_signal(rules):
    r = rules.classify([], "Request 42", "Please export the data for the audit")
    assert (r.category, r.confidence) == ("Data Out", "Low")


def test_accuracy_on_demo_data(rules):
    """The demo generator knows the true type of each issue: the rules must find >= 90 % of them,
    and High-confidence results must be right almost always."""
    issues = demo_snapshot().issues
    results = rules.classify_many(issues)
    pairs = [(r, i["_demo_category"]) for r, i in zip(results, issues) if i["_demo_category"]]
    assert sum(r.category == truth for r, truth in pairs) / len(pairs) >= 0.90
    high = [(r, truth) for r, truth in pairs if r.confidence == "High"]
    assert sum(r.category == truth for r, truth in high) / len(high) >= 0.97
    assert {r.category for r in results} <= set(rules.names)


def test_title_template_and_patterns(rules):
    assert title_template("Add user John Doe to Project ABC-12", rules.vocabulary) == "add user <name> to project <id>"
    pats = discover_patterns(["Reset VPN for Bob", "Reset VPN for Ann", "Unique thing"], min_size=2)
    assert len(pats) == 1 and pats[0].count == 2


def test_category_colours_come_from_the_rules_file(rules):
    colors = rules.color_map(rules.names)
    assert all(colors[c.name] == c.color for c in rules.categories)
    assert len(set(colors.values())) == len(colors)                      # one distinct colour each
    greys = {"#9aa5b1", "#c3cad4", "#808080", "#999999"}
    assert not greys & {v.lower() for v in colors.values()}
    assert rules.color_map(["Data In"])["Data In"] == colors["Data In"]  # tied to the category
    assert rules.color_map(["Billing"])["Billing"].startswith("#")       # category created by a label


def test_undefined_concept_is_reported():
    with pytest.raises(ValueError, match="UNKNOWN"):
        ClassifierConfig(categories=[Category("X", signatures=(("UNKNOWN",),))])


def test_before_after_and_sample(rules):
    issues = demo_snapshot(months=2).issues
    df = build_issues_frame(issues, rules)
    before = legacy_categories(issues)
    assert before is not None and "Others" in before        # the v1 engine had an "Others" bucket
    table = before_after(before, df["category"], rules.ordered_names(df["category"]))
    others = table[table["Category"] == "Others"].iloc[0]
    assert others["After"] == 0 and others["Before (v1)"] > 0
    assert table["After"].sum() == table["Before (v1)"].sum() == len(df)
    smp = random_sample(df, 30, seed=1)
    assert len(smp) == 30 and smp.equals(random_sample(df, 30, seed=1))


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
    assert df.loc[2, "category"] in config.names  # no rule matched: still a real category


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
    matrix = m.monthly_by_category(created, months, config.ordered_names(df["category"]))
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
