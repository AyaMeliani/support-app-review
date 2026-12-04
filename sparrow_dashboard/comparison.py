"""Before / after comparison of the classification, and a reproducible random sample.

"Before" = the v1 engine (``legacy_classifier.py`` + ``config/legacy_categories_v1.toml``),
the one that put issues in "Others". "After" = the current engine.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

import pandas as pd

from .config import PROJECT_ROOT

LEGACY_RULES = PROJECT_ROOT / "config" / "legacy_categories_v1.toml"


def legacy_categories(issues: Sequence[dict[str, Any]], rules: Path = LEGACY_RULES) -> list[str] | None:
    """Category of every issue with the v1 engine, or ``None`` if the legacy files are gone."""
    if not Path(rules).exists():
        return None
    from .legacy_classifier import ClassifierConfig as LegacyConfig

    legacy = LegacyConfig.from_file(Path(rules))
    return [r.category for r in legacy.classify_many(list(issues))]


def before_after(before: Sequence[str] | None, after: pd.Series, order: list[str]) -> pd.DataFrame:
    """One row per category: issues before, after, and the change."""
    after_counts = after.value_counts()
    before_counts = pd.Series(list(before)).value_counts() if before is not None else pd.Series(dtype=int)
    names = list(dict.fromkeys([*order, *before_counts.index, *after_counts.index]))
    total = max(len(after), 1)
    table = pd.DataFrame({
        "Category": names,
        "Before (v1)": [int(before_counts.get(n, 0)) for n in names],
        "After": [int(after_counts.get(n, 0)) for n in names],
    })
    table["Change"] = table["After"] - table["Before (v1)"]
    table["Share after"] = table["After"] / total
    return table[(table["Before (v1)"] > 0) | (table["After"] > 0)].reset_index(drop=True)


def random_sample(df: pd.DataFrame, n: int = 30, seed: int = 0) -> pd.DataFrame:
    """``n`` issues drawn at random (same seed -> same sample), for a manual quality check."""
    if df.empty:
        return df
    return df.sample(n=min(n, len(df)), random_state=seed).sort_values("iid")
