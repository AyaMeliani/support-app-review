"""Synthetic issues in the exact GitLab API shape, for previewing the dashboard
without credentials (``SPARROW_DEMO_MODE=true``). Never used otherwise."""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from .gitlab_client import ProjectSnapshot

_TYPES = {  # share of issues, mean days to resolve
    "Technical Issue": (0.22, 9),
    "Data Out": (0.12, 5),
    "Add User To Project": (0.09, 2),
    "Access & Permissions": (0.07, 2),
    "Data In": (0.05, 6),
    "Create New Project": (0.03, 4),
    "Create New User": (0.03, 1.5),
    "Storage / MinIO": (0.08, 4),
    "Compute / Cluster": (0.07, 6),
    "Monitoring / Grafana": (0.04, 5),
    "Studio": (0.04, 4),
    "API": (0.03, 5),
    "SFS": (0.02, 4),
    "STG": (0.02, 5),
    "Quotas & Resources": (0.03, 3),
    "Feature Request": (0.03, 25),
    "Question / How-To": (0.03, 2),
    None: (0.04, 7),  # vague / noisy titles: classified from similar issues or the fallback
}
# Realistic, messy titles: different entities, wording and languages per type.
_TITLES = {
    "Technical Issue": ["Error when opening project {p}", "Login page returns 500", "Dashboard {p} is very slow",
                        "Pipeline failed on {p}", "Bug: export button broken", "Erreur lors du chargement de {p}",
                        "Timeout on API calls", "Application KO depuis ce matin", "Plantage de l'appli {p}"],
    "Data Out": ["Export data from {p}", "Extract data for {p} audit", "Data out {p} {d}", "Download dataset {f}",
                 "Extraction des données {p}", "Besoin d'un export de {f}", "Récupération des données {p}"],
    "Add User To Project": ["Add user {n} to project {p}", "Please add {n} to {p}", "Ajouter {n} au projet {p}",
                            "Grant {n} access to workspace {p}", "Rajouter {e} dans le groupe {p}"],
    "Access & Permissions": ["Access request for {n}", "Mot de passe bloqué pour {n}", "Droits en lecture sur {p}",
                             "Cannot login with SSO", "Demande d'habilitation {n}", "Reset password {e}"],
    "Data In": ["Import data from {f}", "Upload data {f} into {p}", "Data in - {p} {d}",
                "Chargement du fichier {f}", "Ingestion of {f} for {p}"],
    "Create New Project": ["Create project {p}", "New project request: {p}", "Création projet {p}",
                           "Set up repository {p}"],
    "Create New User": ["Create new user {n}", "New user request for {e}", "Nouvel utilisateur {n}",
                        "Onboarding new employee {n}", "Nouvel arrivant : {n}"],
    "Storage / MinIO": ["Accès bucket MinIO {p}", "MinIO bucket {p} full", "Création d'un bucket pour {p}",
                        "Cannot list objects in S3 bucket {p}", "Clés d'accès MinIO expirées"],
    "Compute / Cluster": ["Pod en CrashLoopBackOff sur {p}", "Spark job {p} stuck", "Install pyspark library on cluster",
                          "Cluster {p} nodes not ready", "GPU indisponible sur le cluster"],
    "Monitoring / Grafana": ["Dashboard Grafana {p} vide", "Grafana alert not firing", "Ajouter une alerte Grafana {p}",
                             "Prometheus metrics missing for {p}"],
    "Studio": ["Jupyter kernel dies in Studio", "Studio notebook {p} ne s'ouvre pas", "Créer un notebook Studio",
               "Studio workspace très lent"],
    "API": ["API {p} returns 401", "Token API expiré", "Swagger apidoc not loading", "Nouvel endpoint pour {p}"],
    "SFS": ["Montage SFS {p} impossible", "SFS share full", "Accès au dossier partagé SFS {p}"],
    "STG": ["Déploiement en STG KO", "STG environment down", "Refresh STG data for {p}"],
    "Quotas & Resources": ["Augmenter le quota CPU de {p}", "Increase memory limit for {p}", "Besoin de plus de RAM {p}",
                           "Quota disque atteint {p}"],
    "Feature Request": ["Evolution : filtre par date dans {p}", "Feature request: dark mode", "Amélioration de l'export {p}",
                        "Suggestion : notifications par mail"],
    "Question / How-To": ["How to create a folder using python?", "Comment partager un fichier ?",
                          "Question sur la facturation", "Is it possible to schedule a job?"],
    None: ["oui", "test", "Misc request", "Suivi {p}", "Follow-up", "Demande {d}", "Urgent !!!"],
}
# Some issues are created from a GitLab issue template: the type is in the description.
_TEMPLATES = {
    "Add User To Project": "## Type de demande\n- [x] Ajout d'un utilisateur à un projet\n- [ ] Création de projet\n\n"
                           "**Utilisateur :** {n}\n**Projet :** {p}",
    "Storage / MinIO": "### Outil concerné\n- [x] MinIO\n- [ ] Grafana\n- [ ] Cluster\n\n### Description\n{p}",
    "Data Out": "## Data request\n**Direction:** export / extraction\n**Dataset:** {f}",
    None: "Bonjour,\n\nMerci de regarder.\n\n```\nimport pandas as pd\nError: something\n```",
}
_PROJECTS = ["Atlas", "Orion", "PX-204", "Helios", "Nova", "Sales-EU", "ALPHA-12", "Zephyr"]
_FILES = ["sales_2024.csv", "customers.xlsx", "Q3 export", "stock.csv", "ledger.parquet"]
_LABEL_VARIANTS = {
    "Technical Issue": ["bug", "Technical Issue", "incident"],
    "Storage / MinIO": ["minio", "storage"],
    "Compute / Cluster": ["cluster", "kubernetes"],
    "Monitoring / Grafana": ["grafana"],
    "Feature Request": ["enhancement", "evolution"],
    "Access & Permissions": ["access"],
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
            labels = [rng.choice(_LABEL_VARIANTS[kind])] if kind in _LABEL_VARIANTS and rng.random() < 0.35 else []
            if rng.random() < 0.2:
                labels.append(rng.choice(["priority::high", "priority::low", "customer"]))
            assignees = [_user(rng.choice(_PEOPLE))] if rng.random() > 0.08 else []
            milestone = rng.choice(_MILESTONES)
            fill = dict(
                n=rng.choice(_PEOPLE + ["John Doe", "Sarah Lee", "Ahmed Ali"]),
                e=rng.choice(["jane.doe@corp.com", "a.ali@corp.com", "b.diallo@corp.com"]),
                p=rng.choice(_PROJECTS), f=rng.choice(_FILES),
                d=(created - timedelta(days=rng.randint(0, 60))).strftime("%Y-%m-%d"),
            )
            issues.append({
                "id": 100000 + iid, "iid": iid,
                "title": rng.choice(_TITLES[kind]).format(**fill),
                "description": (_TEMPLATES[kind].format(**fill) if kind in _TEMPLATES and rng.random() < 0.3
                                else ""),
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
                "_demo_category": kind,  # ground truth, only used by tests to measure accuracy
            })
        cursor = (cursor + timedelta(days=32)).replace(day=1)

    return ProjectSnapshot(
        project={"name": "Sparrow (demo data)", "path_with_namespace": "demo/sparrow",
                 "web_url": "https://gitlab.example.com/demo/sparrow"},
        issues=issues,
        warnings=["Demo mode: the data below is synthetic. Unset SPARROW_DEMO_MODE to use GitLab."],
    )
