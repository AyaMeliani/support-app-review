"""Synthetic issues in the exact GitLab API shape, for previewing the dashboard
without credentials (``SPARROW_DEMO_MODE=true``). Never used otherwise."""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from .gitlab_client import ProjectSnapshot

_TYPES = {
    "Technical Issue": (0.40, 9),
    "Add User To Project": (0.20, 2),
    "Create New Project": (0.08, 4),
    "Create New User": (0.12, 1.5),
    "Data In": (0.08, 6),
    "Data Out": (0.05, 5),
    None: (0.07, 7),  # unlabelled -> "Others"
}
# Realistic, messy titles: different entities, wording and languages per type.
_TITLES = {
    "Technical Issue": ["Error when opening project {p}", "Login not working for {n}", "Dashboard {p} is very slow",
                        "Pipeline failed on {p}", "Cannot access {p} - 500 error", "Bug: export button broken",
                        "Erreur lors du chargement de {p}", "Timeout on API calls"],
    "Add User To Project": ["Add user {n} to project {p}", "Please add {n} to {p}", "Grant {n} access to workspace {p}",
                            "Ajouter {n} au projet {p}", "Access request: {n} on {p}", "Add {e} to project {p}"],
    "Create New Project": ["Create project {p}", "New project request: {p}", "Create new workspace for {p}",
                           "Creation projet {p}", "Set up repository {p}"],
    "Create New User": ["Create new user {n}", "New user request for {e}", "Create account for {n}",
                        "Nouvel utilisateur {n}", "Onboarding new employee {n}"],
    "Data In": ["Import data from {f}", "Upload data {f} into {p}", "Data in - {p} {d}", "Load data file {f}",
                "Ingestion of {f} for {p}"],
    "Data Out": ["Export data from {p}", "Extract data for {p} audit", "Data out {p} {d}", "Download dataset {f}",
                 "Extraction des donnees {p}"],
    None: ["Question about invoice", "Meeting notes {d}", "Update documentation", "Follow-up on {p}",
           "How to configure SSO?", "Misc request"],
}
_PROJECTS = ["Atlas", "Orion", "PX-204", "Helios", "Nova", "Sales-EU", "ALPHA-12", "Zephyr"]
_FILES = ["sales_2024.csv", "customers.xlsx", "Q3 export", "stock.csv", "ledger.parquet"]
_LABEL_VARIANTS = {
    "Technical Issue": ["bug", "Technical Issue", "incident"],
    "Add User To Project": ["user-request", "Add User To Project", "access"],
    "Create New Project": ["new-project", "Create New Project"],
    "Create New User": ["new-user", "Create New User"],
    "Data In": ["Data In", "import"],
    "Data Out": ["Data Out", "export"],
}
_PEOPLE = ["Alice Martin", "Bruno Diallo", "Chloé Bernard", "David Nguyen", "Emma Rossi"]
_AUTHORS = _PEOPLE + ["Service Desk", "Farid Haddad", "Grace Kim"]
_MILESTONES = [None, None, "Sprint 42", "Sprint 43", "Q3 Release"]


def _user(name: str) -> dict:
    return {"name": name, "username": name.lower().replace(" ", ".")}


def demo_snapshot(months: int = 14, seed: int = 7) -> ProjectSnapshot:
    rng = random.Random(seed)
    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=30 * months)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    names = list(_TYPES)
    weights = [w for w, _ in _TYPES.values()]

    issues = []
    iid = 0
    cursor = start
    while cursor < now:
        month_volume = int(rng.gauss(130, 22) * (1 + (cursor - start).days / 3000))
        for _ in range(max(month_volume, 40)):
            created = cursor + timedelta(days=rng.random() * 30, hours=rng.random() * 24)
            if created >= now:
                continue
            iid += 1
            kind = rng.choices(names, weights)[0]
            mean_days = _TYPES[kind][1]
            resolve = timedelta(days=rng.expovariate(1 / mean_days))
            closed = created + resolve
            is_closed = closed < now and rng.random() > 0.03
            # only ~35% of issues are labelled, like in real projects
            labels = [rng.choice(_LABEL_VARIANTS[kind])] if kind and rng.random() < 0.35 else []
            if rng.random() < 0.2:
                labels.append(rng.choice(["priority::high", "priority::low", "customer"]))
            assignees = [_user(rng.choice(_PEOPLE))] if rng.random() > 0.08 else []
            milestone = rng.choice(_MILESTONES)
            issues.append({
                "id": 100000 + iid, "iid": iid,
                "title": rng.choice(_TITLES[kind]).format(
                    n=rng.choice(_PEOPLE + ["John Doe", "Sarah Lee", "Ahmed Ali"]),
                    e=rng.choice(["jane.doe@corp.com", "a.ali@corp.com", "b.diallo@corp.com"]),
                    p=rng.choice(_PROJECTS), f=rng.choice(_FILES),
                    d=(created - timedelta(days=rng.randint(0, 60))).strftime("%Y-%m-%d"),
                ),
                "description": "Demo issue",
                "state": "closed" if is_closed else "opened",
                "created_at": created.isoformat(),
                "updated_at": (closed if is_closed else created).isoformat(),
                "closed_at": closed.isoformat() if is_closed else None,
                "labels": labels, "assignees": assignees,
                "author": _user(rng.choice(_AUTHORS)),
                "closed_by": _user(assignees[0]["name"]) if is_closed and assignees else None,
                "milestone": {"title": milestone} if milestone else None,
                "web_url": f"https://gitlab.example.com/demo/sparrow/-/issues/{iid}",
                "issue_type": "issue", "confidential": False, "user_notes_count": rng.randint(0, 8),
            })
        cursor = (cursor + timedelta(days=32)).replace(day=1)

    return ProjectSnapshot(
        project={"name": "Sparrow (demo data)", "path_with_namespace": "demo/sparrow",
                 "web_url": "https://gitlab.example.com/demo/sparrow"},
        issues=issues,
        warnings=["Demo mode: the data below is synthetic. Unset SPARROW_DEMO_MODE to use GitLab."],
    )
