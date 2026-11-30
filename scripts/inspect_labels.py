"""Inspect labels, title patterns and classification results of the GitLab project.

Use this once when setting up the dashboard to decide which labels should map
to which issue type in ``config/categories.toml``.

    python scripts/inspect_labels.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sparrow_dashboard.classifier import ClassifierConfig, discover_patterns  # noqa: E402
from sparrow_dashboard.config import ConfigError, load_settings  # noqa: E402
from sparrow_dashboard.gitlab_client import GitLabClient, GitLabError  # noqa: E402
from sparrow_dashboard.processing import build_issues_frame, label_usage  # noqa: E402


def main() -> int:
    try:
        settings = load_settings()
        if settings.demo_mode:
            from sparrow_dashboard.demo import demo_snapshot

            snapshot = demo_snapshot()
        else:
            client = GitLabClient(settings)
            print(f"Fetching issues from {settings.gitlab_url} / {settings.project_ref} ...")
            snapshot = client.fetch_snapshot(
                on_page=lambda page, total: print(f"  page {page}/{total or '?'}", end="\r")
            )
            print()
    except (ConfigError, GitLabError) as exc:
        print(f"ERROR: {getattr(exc, 'user_message', exc)}")
        return 1

    config = ClassifierConfig.from_file(settings.categories_file)
    df = build_issues_frame(snapshot.issues, config, settings.timezone)
    print(f"\nProject: {snapshot.project.get('name_with_namespace') or snapshot.project.get('name')}")
    print(f"Issues: {len(df)}  (open: {(df['state'] == 'opened').sum()}, closed: {(df['state'] == 'closed').sum()})")

    if snapshot.labels:
        print(f"\nProject labels defined in GitLab ({len(snapshot.labels)}):")
        for lbl in sorted(snapshot.labels, key=lambda x: x.get("name", "").lower()):
            print(f"  - {lbl.get('name')}")

    usage = label_usage(df, config)
    print("\nLabels used on issues (issues count, mapped to a category?):")
    for row in usage.itertuples():
        print(f"  {'OK ' if row.mapped else '-- '} {row.issues:6d}  {row.label}")

    print("\nResulting classification:")
    print(df["category"].value_counts().to_string())
    print("\nClassified by:")
    print(df["category_source"].value_counts().to_string())
    print("\nConfidence:")
    print(df["category_confidence"].value_counts().to_string())

    others = df[df["category"] == config.default_category]
    patterns = discover_patterns(others["title"].tolist(), min_size=2, vocabulary=config.vocabulary)
    print(f"\nRecurring title patterns among '{config.default_category}' ({len(others)} issues):")
    for pat in patterns[:30]:
        print(f"  {pat.count:5d}  {pat.key:35s}  e.g. {pat.examples[0]!r}")
    if not patterns:
        print("  (none)")
    print(f"\nSample of titles still in '{config.default_category}':")
    for title in others["title"].head(25):
        print(f"  - {title}")

    scoped = sorted({lbl.split("::")[0] for lbls in df["labels"] for lbl in lbls if "::" in lbl})
    if scoped:
        print(f"\nScoped label prefixes found: {', '.join(scoped)}")
        print("If one of them encodes the issue type, set `scoped_label_prefix` in the categories file.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
