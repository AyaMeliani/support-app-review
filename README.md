# 🚀 Sparrow — GitLab Issues Analytics

A Streamlit dashboard that reads the Sparrow project's issues directly from the
GitLab API and gives the team and management an overview of issue activity.

## 1. What the dashboard does

The dashboard loads every issue of the configured GitLab project through the API
(nothing is entered by hand) and shows the following sections:

| Section | Answers |
|---|---|
| **Header** | Project, selected period, last refresh, how many issues match the filters. |
| **KPI cards** | Total issues (created in the period), open issues, closed issues, issues this month, average resolution time and issues that need attention (open for more than 30 days). A ↑/↓ change is shown **only when it can be calculated correctly**: the data must cover the whole comparison window (for example, no "vs previous period" if GitLab has no issues that old). |
| **Monthly issue evolution** (main chart) | Stacked bars with one colour per category and the monthly total above each bar. Count / Share % toggle and a data table. |
| **Trend & category mix** | Issues created per month with a linear trend line and an increasing/decreasing/stable note, plus the share of each category. |
| **Open vs closed** | Opened (orange) vs closed (green) per month, the current open/closed split, and the open backlog at the end of each month. |
| **Resolution time & workload** | Average, median and 90th percentile; median by category and by month; open/closed issues per assignee. |
| **Issue details** | Every issue with category colour, 🟢/🟠 status, dates, assignee, labels, resolution time and a clickable GitLab link. CSV export. |
| **🔎 Classification details** | For each issue: title, labels, detected category, confidence and reason. Also recurring title patterns, unmapped labels and data-quality notes. |

The sidebar filters apply to every KPI and chart: title search, period, status,
category, assignee, GitLab label, milestone and author. A **Reset filters** button clears them all.

**How dates are counted**

* *Created in period*: the issue's `created_at` falls inside the selected dates.
* *Closed in period*: the issue's `closed_at` falls inside the selected dates, whenever the issue was created.
* *Open issues* is the current open count. It uses every filter except the dates.
* *Resolution time* is `closed_at − created_at`. It is calculated only for closed issues, using the issues closed in the period.
* Closed issues with no `closed_at` date still count as closed. They are left out of the monthly closed counts and resolution times, and the diagnostics panel reports how many there are.
* Months are calculated in `DASHBOARD_TIMEZONE` (UTC by default).

## 2. Project structure

```
app.py                         UI: page layout and sections (header -> KPIs -> charts -> table -> debug)
sparrow_dashboard/
  config.py                    Settings from env vars / .env / Streamlit secrets
  gitlab_client.py             GitLab API: auth, pagination, retries, errors
  processing.py                Data cleaning: raw GitLab JSON -> tidy, classified DataFrame
  classifier.py                Classification engine (no Streamlit; reusable from scripts)
  comparison.py                Before/after comparison and random sample for quality checks
  legacy_classifier.py         The old v1 engine, kept ONLY for the before/after comparison
  metrics.py                   Analytics: filters, KPIs, comparisons, trends, backlog, resolution
  charts.py                    Visualisation: Plotly figures
  theme.py                     Status colours, spare category colours and CSS
  components.py                HTML UI pieces: header, KPI cards, sections, badges, empty states
  filters_ui.py                Sidebar filter widgets and reset
  demo.py                      Realistic synthetic data for previewing without GitLab
config/categories.toml         Classification rules and category colours  <- edit this to change categories
config/overrides.toml          Manual category per issue (iid = "Category"), wins over every rule
config/legacy_categories_v1.toml  Rules of the v1 engine (before/after comparison only)
scripts/analyze_issues.py      Full analysis report of the real issues (keywords, topics, taxonomy, checks)
scripts/inspect_labels.py      Quick console check: labels, classification, low-confidence titles
reports/                       Output of analyze_issues.py (git-ignored: contains issue titles)
tests/                         pytest suite (classifier, metrics, pagination)
```

## 3. Requirements

* Python 3.11 or later (the categories file is read with the built-in `tomllib`)
* `streamlit`, `pandas`, `plotly`, `requests`, `python-dotenv` and `scikit-learn` (see `requirements.txt`).
  scikit-learn finds similar issues for the classification; it runs locally. Without it, the app still
  works and falls back to a simpler word-overlap similarity.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt          # add -r requirements-dev.txt for tests
```

## 4. GitLab authentication

1. In GitLab, open **User settings → Access tokens** (or use a project or group access token).
2. Create a token with the **`read_api`** scope only. The account needs at least Reporter access to the project.
3. Give the token to the app in **one** of these ways:
   * **`.env` file** (local use): `cp .env.example .env`, then set `GITLAB_TOKEN=...`
   * **Environment variable**: `export GITLAB_TOKEN=...` (PowerShell: `$env:GITLAB_TOKEN="..."`)
   * **Streamlit secrets** (Streamlit Cloud or a server): copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml`

Settings are read from real environment variables first, then the `.env` file,
then Streamlit secrets. Only the file named exactly `.env`, in the project
folder, is read. `.env.example` is just a template. Edits to `.env` take effect
when you refresh the browser page; you don't need to restart the app. `.env`
and `secrets.toml` are git-ignored. Never commit a real token.

## 5. GitLab project

| Variable | Required | Description |
|---|---|---|
| `GITLAB_URL` | no (default `https://gitlab.com`) | Base URL of your GitLab instance |
| `GITLAB_TOKEN` | **yes** | Access token with `read_api` |
| `GITLAB_PROJECT_ID` | **yes** | Numeric ID (shown on the project page), full path `group/sub/sparrow`, or the project URL (the host is taken from the URL) |
| `GITLAB_CACHE_TTL_SECONDS` | no (1800) | How long data is cached before it is fetched again automatically |
| `GITLAB_ISSUES_CREATED_AFTER` | no | e.g. `2024-01-01`, to fetch only recent issues on very large projects |
| `GITLAB_MAX_PAGES` | no (500) | Maximum number of pages of 100 issues to fetch |
| `GITLAB_REQUEST_TIMEOUT` | no (30) | Timeout in seconds for each request |
| `GITLAB_VERIFY_SSL` | no (true) | For internal certificate authorities, prefer `REQUESTS_CA_BUNDLE=/path/ca.pem` |
| `DASHBOARD_TIMEZONE` | no (UTC) | e.g. `Europe/Paris`. Sets which month an issue falls in |
| `SPARROW_CATEGORIES_FILE` | no | Alternative categories file |
| `SPARROW_DEMO_MODE` | no (false) | `true` shows synthetic data so you can preview without GitLab |

## 6. Launch

```bash
streamlit run app.py
```

Then open http://localhost:8501. If the configuration is missing or wrong, the
app shows a setup screen or an error that explains the problem: invalid or
expired token (401), missing permissions (403), unknown project (404), GitLab
unreachable, SSL problems, or a project with no issues.

To preview without GitLab access: `SPARROW_DEMO_MODE=true streamlit run app.py`
(PowerShell: `$env:SPARROW_DEMO_MODE="true"; streamlit run app.py`).

## 7. How issues are classified

Each issue gets **exactly one real category**. There is no "Others" or "Unknown" category.
Everything runs locally; issue content is never sent to an external service.

**Order of decision**

| Step | What is used | Confidence |
|---|---|---|
| 0. **Manual override** | `config/overrides.toml` (`412 = "Storage / MinIO"`), then a GitLab label `category::<name>` | **Manual** |
| 1. **Score of each category** | GitLab labels ×3, title ×3, issue-template sections ×2 (headings, `**Field:**` lines, ticked `[x]` boxes), rest of the description ×1 | High / Medium / Low |
| 2. **Similar issues** | No rule matched: TF-IDF + cosine similarity with the issues already classified (nearest neighbours, scikit-learn) | Low (Medium if very similar) |
| 3. **Fallback** | Empty title and nothing similar ("oui", "Urgent !!!"): the most frequent category | Low |

**The score.** Inside each field, a category earns points for:
* a **signature**, which is a combination of *concepts* that must all be present (ADD + USER + PROJECT);
* a **pattern** (regular expression);
* **strong keywords**, which are decisive words such as tool names (`minio`, `grafana`, `k8s`);
* **keywords**, which are synonyms, variants, abbreviations and common typos.

Labels earn points when they match exactly or contain a word group. The total is multiplied by the
category's `weight`. The best score wins, and the category listed first wins a tie.

**Normalisation.** The text is put in lower case, and accents and punctuation are removed. Names,
e-mails, IDs (`PX-204`), dates and numbers are masked, but `k8s`, `s3` and `2fa` are kept. Plural and
verb endings are tolerated in both English and French: user/users, export/exported,
ajout/ajouter/ajoutée. Concepts group synonyms in both languages, so "Add user John to project X",
"Grant Sarah access to workspace ALPHA-12" and "Ajouter Ahmed au projet Atlas" all land in the same
category. In descriptions, code blocks, logs, quoted lines and *unticked* template options are ignored.

**Confidence (0–100).** The score combines how strong the evidence is with how far ahead the winner is
of the runner-up. Thresholds are in `[confidence]`. When two categories are close, the reason says so,
for example `title: 'minio'  (runner-up: Access & Permissions)`. On the demo data, whose true category is
known, the High results were 100 % right, Medium 92 % and Low 76 %. That is why the Low ones are the
ones to check.

**Checking and correcting**
* **Issue details** table: *Confidence* and *Why this category* columns, plus a **⚠️ Low confidence only** toggle.
* **🔎 Classification details**:
  * per-issue details;
  * **Before / after**, comparing the v1 engine with the current one;
  * a **Random sample (30)**;
  * recurring title patterns among low-confidence issues;
  * labels that are not mapped yet.
* To fix one issue, add `<iid> = "<Category>"` to `config/overrides.toml`, or put the GitLab label
  `category::<name>` on it. To fix a group of issues, add a keyword in `config/categories.toml`.

**Analysing the real issues.** `python scripts/analyze_issues.py` writes `reports/analyse_issues_<date>.md`
and a CSV that opens in Excel. The report covers:
* an overview;
* all labels, including scoped ones such as `type::` and `team::`;
* issue-template sections;
* the most frequent words and 2–3 word expressions in French and English;
* acronyms and tool names the rules don't know yet;
* topics matched by the rules;
* automatic topic groups (TF-IDF + KMeans), with 10 real titles each;
* the taxonomy with counts, confidence and 10 examples per category;
* before / after;
* 30 random issues;
* the low-confidence issues.

The report contains issue titles, so `reports/` is git-ignored.

## 8. Adding or changing categories

Edit `config/categories.toml`. No code change is needed, and changes apply on the next browser refresh.
Write terms in lower case without accents.

```toml
[concepts]
INCREASE = ["increase", "augmenter", "plus de", "upgrade"]
RESOURCE = ["quota", "cpu", "ram", "memory", "memoire", "disk", "disque"]

[[categories]]
name = "Quotas & Resources"               # name shown in the dashboard
description = "More quota, CPU, RAM..."   # shown in the analysis report
color = "#A21CAF"                         # fixed colour: chart, legend, badges, tables
weight = 1.0                              # multiplies the score (0.8 = loses ties more easily)
labels = ["quota", "resources"]           # exact GitLab labels (case / accents / - _ ignored)
label_keywords = [["quota"]]              # words inside a label
signatures = [["INCREASE", "RESOURCE"]]   # all these concepts present
patterns = ['^quota\b']                    # regex on title / template sections
strong_keywords = ["quota", "quotas"]     # decisive words
keywords = ["limit", "limite", "capacity"] # supporting words, typos, abbreviations
```

* **Order matters.** It breaks ties and sets the stacking order of the monthly chart, where the first
  category is at the bottom.
* **Colours.** Use one vivid colour per category, and no grey. The current palette was checked with a
  colour-vision-deficiency validator in the order of the file, so neighbouring segments stay distinct
  for colour-blind readers. If you reorder the categories or add one, pick a colour that differs
  clearly from its neighbours.
* **Unused categories.** A category with 0 issues in the analysis report can be deleted. A topic group
  with no fitting category deserves a new one.

## 9. Refreshing the data

* Data from GitLab is cached for `GITLAB_CACHE_TTL_SECONDS` (30 minutes by default), so changing filters does not call the API again.
* **🔄 Refresh data** at the top of the sidebar clears the cache and fetches everything again straight away.
* The sidebar shows when the data was last loaded.
* Issues are fetched 100 per page, following GitLab's `Link` header (with `X-Next-Page` as a fallback), so projects with thousands of issues load correctly. Duplicate issues are removed. Rate limits (429) and temporary server errors are retried with backoff.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```
