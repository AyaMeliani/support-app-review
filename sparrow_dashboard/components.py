"""Small HTML building blocks for the Streamlit UI (header, KPI cards, sections...).

Everything that is rendered as raw HTML is escaped here, so issue titles,
labels or project names can never inject markup.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape

import streamlit as st

from . import theme as t


def inject_css() -> None:
    st.markdown(t.CSS, unsafe_allow_html=True)


def _html(markup: str) -> None:
    st.markdown(markup, unsafe_allow_html=True)


# --------------------------------------------------------------------------- #
# Header
# --------------------------------------------------------------------------- #
def header(title: str, subtitle: str, chips: list[str], link: tuple[str, str] | None = None) -> None:
    """Gradient banner. ``chips`` are plain strings (escaped); ``link`` is ``(text, url)``."""
    parts = [f'<span class="sp-chip">{escape(c)}</span>' for c in chips]
    if link and link[1]:
        parts.insert(0, f'<span class="sp-chip">📁 <a href="{escape(link[1], quote=True)}" target="_blank">'
                        f'{escape(link[0])}</a></span>')
    _html(
        f'<div class="sp-hero"><h1>{escape(title)}</h1><p class="sp-sub">{escape(subtitle)}</p>'
        f'<div class="sp-chips">{"".join(parts)}</div></div>'
    )


# --------------------------------------------------------------------------- #
# KPI cards
# --------------------------------------------------------------------------- #
@dataclass
class Kpi:
    label: str
    value: str
    icon: str
    color: str
    soft: str
    unit: str = ""
    delta: float | None = None          # relative change, e.g. 0.12 for +12 %
    delta_good_when_up: bool | None = True   # None -> neutral colouring
    foot: str = ""                      # text after the delta ("vs previous period")
    help: str = ""


def _delta_html(k: Kpi) -> str:
    if k.delta is None:
        return ""
    arrow = "↑" if k.delta > 0.0005 else "↓" if k.delta < -0.0005 else "→"
    if abs(k.delta) < 0.0005 or k.delta_good_when_up is None:
        cls = "flat"
    else:
        cls = "good" if (k.delta > 0) == k.delta_good_when_up else "bad"
    return f'<span class="sp-delta {cls}">{arrow} {abs(k.delta):.1%}</span>'


def kpi_cards(kpis: list[Kpi]) -> None:
    cards = []
    for k in kpis:
        unit = f'<span class="sp-kpi-unit">{escape(k.unit)}</span>' if k.unit else ""
        cards.append(
            f'<div class="sp-kpi" style="--accent:{k.color};--soft:{k.soft}" title="{escape(k.help, quote=True)}">'
            f'<div class="sp-kpi-top"><span class="sp-kpi-label">{escape(k.label)}</span>'
            f'<span class="sp-kpi-icon">{k.icon}</span></div>'
            f'<div class="sp-kpi-value">{escape(k.value)}{unit}</div>'
            f'<div class="sp-kpi-foot">{_delta_html(k)}{escape(k.foot)}</div></div>'
        )
    _html(f'<div class="sp-kpis">{"".join(cards)}</div>')


# --------------------------------------------------------------------------- #
# Sections, cards, badges, empty states
# --------------------------------------------------------------------------- #
def section(title: str, subtitle: str = "", icon: str = "📊", soft: str = t.BLUE_SOFT) -> None:
    sub = f"<p>{escape(subtitle)}</p>" if subtitle else ""
    _html(
        f'<div class="sp-section"><div class="sp-section-icon" style="--soft:{soft}">{icon}</div>'
        f'<div><h3>{escape(title)}</h3>{sub}</div></div>'
    )


def card_title(title: str, subtitle: str = "") -> None:
    sub = f'<p class="sp-card-sub">{escape(subtitle)}</p>' if subtitle else ""
    _html(f'<p class="sp-card-title">{escape(title)}</p>{sub}')


def insight(text: str, color: str, soft: str, icon: str = "") -> None:
    _html(f'<span class="sp-insight" style="color:{color};background:{soft}">{icon} {escape(text)}</span>')


def category_badges(names: list[str], colors: dict[str, str], counts: dict[str, int] | None = None) -> None:
    items = []
    for n in names:
        c = colors.get(n, t.OTHERS_COLOR)
        count = f" · {counts[n]:,}" if counts and n in counts else ""
        items.append(
            f'<span class="sp-badge" style="--c:{c};--soft:{t.tint(c, 0.10)};--line:{t.tint(c, 0.30)}">'
            f'<span class="sp-dot"></span>{escape(n)}{count}</span>'
        )
    _html(f'<div class="sp-badges">{"".join(items)}</div>')


def empty_state(message: str = "No issues found for the selected filters.",
                hint: str = "Try widening the date range or clearing some filters.", icon: str = "🔍") -> None:
    _html(f'<div class="sp-empty"><div class="sp-empty-icon">{icon}</div><b>{escape(message)}</b>{escape(hint)}</div>')
