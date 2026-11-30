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
  metrics.py                   Analytics: filters, KPIs, comparisons, trends, backlog, resolution
  charts.py                    Visualisation: Plotly figures
  theme.py                     Central colours (CATEGORY_COLORS, status colours) and CSS
  components.py                HTML UI pieces: header, KPI cards, sections, badges, empty states
  filters_ui.py                Sidebar filter widgets and reset
  demo.py                      Realistic synthetic data for previewing without GitLab
config/categories.toml         Classification rules  <- edit this to change categories
scripts/inspect_labels.py      CLI: labels, recurring title patterns and classification results
tests/                         pytest suite (classifier, metrics, pagination)
```

## 3. Requirements

* Python 3.11 or later (the categories file is read with the built-in `tomllib`)
* `streamlit`, `pandas`, `plotly`, `requests` and `python-dotenv` (see `requirements.txt`)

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

Each issue gets **exactly one** category. Signals are scored, strongest first,
and each result has a **confidence** and a **reason**:

| Signal | Example | Confidence |
|---|---|---|
| 1. **GitLab label**: exact name, or a scoped label `Type::X` | `bug` → Technical Issue | **High** |
| 1b. **Label keywords**: a label containing all the words of a group | `project-user` → Add User To Project | Medium (High if the title agrees) |
| 2. **Title pattern**: a combination of *concepts* in the title | "Add user John to project X" → ADD + USER + PROJECT | **Medium** |
| 3. **Description**: the same concepts, as weaker evidence | | Low |
| 4. **Similar titles**: shares at least 50% of its words with already-classified issues | | Low |
| 5. Nothing matched → **Others** | "oui", "test" | None |

**Why different titles end up in the same category.** Before matching, titles
are normalised: lower-cased, accents removed, and e-mails, URLs, UUIDs, dates,
`#refs`, numbers, IDs such as `PX-204`, and quoted or capitalised names are
removed. Then synonyms (English and French) are mapped to **concepts**, for
example ADD = add / grant / invite / ajouter, and USER = user / member /
account / utilisateur. "Add user John to project X", "Grant Sarah access to
workspace ALPHA-12" and "Ajouter Ahmed au projet Atlas" therefore all become
the same business type. Categories describe the *type* of request, never the
entity it mentions.

Labels always beat title signals. `priority` breaks real conflicts: "Error when
creating a project" is a Technical Issue, not a project request.

**Tuning against real data.** Open **🔎 Classification details**, or run
`python scripts/inspect_labels.py`:
* *Per-issue details*: check each issue's detected category, confidence and reason.
* *Recurring title patterns*: titles that share the same leading words once entities are removed. A large group still in "Others" is a candidate for a new rule.
* *GitLab labels*: labels that are not mapped yet.

## 8. Adding or changing categories

Edit `config/categories.toml`. No code changes are needed, and the changes apply on the next browser refresh:

```toml
[concepts]
ACCESS = ["access", "permission", "right", "role", "acces", "droit"]

[[categories]]
name = "Access Request"                       # name shown in the dashboard
labels = ["access", "Type::Access Request"]   # exact GitLab labels   -> High
label_keywords = [["access"], ["permission"]] # words inside a label  -> Medium/High
signatures = [["ACCESS"], ["ADD", "ACCESS"]]  # concepts in the title -> Medium
patterns = ['^request access']             # regex on title / title shape
keywords = ["vpn"]                            # weak single words     -> Low
priority = 0                                  # tie-breaker bonus
color = "#c2410c"                             # optional
```

* Default colours are in `sparrow_dashboard/theme.py` (`CATEGORY_COLORS`). A category keeps the same colour in every chart, badge and table, whatever the filters. The palette was checked for colour-blind readers, and it avoids the status colours (blue = total, green = closed, orange = open, red = attention).
* Keep it to a handful of business categories. "Others" should only hold issues that really can't be classified.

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
