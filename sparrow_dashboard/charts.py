"""Plotly figure builders (visualisation layer). All charts share one visual style.

Design rules: one y-axis per chart, recessive grid, rounded bars with a 2px
surface gap between stacked segments, a fixed colour per category taken from
``theme``, meaningful status colours (open = orange, closed = green), and a
hover tooltip on every mark. Callers show an empty state instead of calling
these functions with no data.
"""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go

from . import theme as t

MONTH_FMT = "%b %Y"


def _style(fig: go.Figure, *, height: int = 360, y_title: str | None = None, legend: bool = True) -> go.Figure:
    fig.update_layout(
        height=height,
        margin=dict(l=4, r=8, t=40 if legend else 14, b=4),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family=t.FONT, size=13, color=t.TEXT),
        hoverlabel=dict(bgcolor="white", bordercolor="#e2e8f0", font=dict(family=t.FONT, color=t.TEXT, size=13)),
        showlegend=legend,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0, title_text="",
                    font=dict(size=12, color=t.TEXT)),
        bargap=0.28,
        barcornerradius=5,
    )
    fig.update_xaxes(showgrid=False, linecolor=t.AXIS, tickfont=dict(color=t.TEXT_MUTED, size=12), ticks="")
    fig.update_yaxes(
        showgrid=True, gridcolor=t.GRID, zeroline=False, tickfont=dict(color=t.TEXT_MUTED, size=12),
        title_text=y_title, title_font=dict(color=t.TEXT_MUTED, size=12), rangemode="tozero",
    )
    return fig


def _month_axis(fig: go.Figure, months: pd.Index, compact: bool = False) -> None:
    """One tick per month, thinned out for long ranges or narrow charts."""
    if len(months) == 0:
        return
    limit = 8 if compact else 18
    step = 1 if len(months) <= limit else 2 if len(months) <= 2 * limit else 3 if len(months) <= 48 else 6
    ticks = months[::step]
    fig.update_xaxes(tickmode="array", tickvals=ticks, ticktext=[x.strftime(MONTH_FMT) for x in ticks], tickangle=0)


# --------------------------------------------------------------------------- #
# 1. Headline: monthly issues stacked by category
# --------------------------------------------------------------------------- #
def stacked_category_chart(matrix: pd.DataFrame, colors: dict[str, str], percent: bool = False) -> go.Figure:
    totals = matrix.sum(axis=1)
    data = matrix.div(totals.replace(0, pd.NA), axis=0).fillna(0) * 100 if percent else matrix
    fig = go.Figure()
    for cat in matrix.columns:
        if matrix[cat].sum() == 0:
            continue
        fig.add_bar(
            x=data.index, y=data[cat], name=cat,
            marker=dict(color=colors.get(cat), line=dict(color=t.SURFACE, width=2)),
            customdata=list(zip(matrix[cat], totals)),
            hovertemplate=(
                f"<b>{cat}</b><br>%{{x|%B %Y}}<br>%{{customdata[0]}} of %{{customdata[1]}} issues"
                + (" (%{y:.0f}%)" if percent else "") + "<extra></extra>"
            ),
        )
    if not percent:
        fig.add_scatter(
            x=totals.index, y=totals.values, mode="text", text=[f"<b>{v:,}</b>" if v else "" for v in totals],
            textposition="top center", textfont=dict(color=t.TEXT, size=13),
            showlegend=False, hoverinfo="skip", cliponaxis=False,
        )
    # the coloured category badges above the chart act as its legend (with counts)
    _style(fig, height=450, y_title="% of issues" if percent else "Issues created", legend=False)
    fig.update_layout(barmode="stack", legend_traceorder="normal", bargap=0.75 if len(matrix) <= 2 else 0.28)
    fig.update_yaxes(range=[0, 100] if percent else [0, max(totals.max(), 1) * 1.15])
    if percent:
        fig.update_yaxes(ticksuffix="%")
    _month_axis(fig, matrix.index)
    return fig


# --------------------------------------------------------------------------- #
# 2. Volume trend
# --------------------------------------------------------------------------- #
def volume_trend_chart(created: pd.Series, trend: pd.Series | None) -> go.Figure:
    fig = go.Figure()
    fig.add_scatter(
        x=created.index, y=created.values, name="Issues created", mode="lines+markers",
        line=dict(color=t.BLUE, width=3, shape="spline", smoothing=0.6),
        marker=dict(size=9, color=t.BLUE, line=dict(color=t.SURFACE, width=2)),
        fill="tozeroy", fillcolor=t.tint(t.BLUE, 0.10),
        hovertemplate="%{x|%B %Y}<br><b>%{y}</b> issues created<extra></extra>",
    )
    if trend is not None:
        fig.add_scatter(
            x=trend.index, y=trend.values, name="Trend", mode="lines",
            line=dict(color=t.TEXT_MUTED, width=2, dash="dash"),
            hovertemplate="%{x|%B %Y}<br>Trend: <b>%{y:.1f}</b><extra></extra>",
        )
    # label the latest value directly
    fig.add_annotation(x=created.index[-1], y=created.iloc[-1], text=f"<b>{created.iloc[-1]:,}</b>",
                       showarrow=False, yshift=18, font=dict(color=t.BLUE, size=13))
    _style(fig, height=340, y_title="Issues", legend=trend is not None)
    fig.update_yaxes(range=[0, max(created.max(), 1) * 1.22])
    fig.update_layout(hovermode="x unified")
    _month_axis(fig, created.index, compact=True)
    return fig


# --------------------------------------------------------------------------- #
# 3. Category distribution
# --------------------------------------------------------------------------- #
def category_distribution_chart(summary: pd.DataFrame, colors: dict[str, str]) -> go.Figure:
    data = summary[summary["Issues"] > 0].sort_values("Issues")
    fig = go.Figure(go.Bar(
        y=data["Type"], x=data["Issues"], orientation="h",
        marker=dict(color=[colors.get(c) for c in data["Type"]], line=dict(color=t.SURFACE, width=1)),
        text=[f"<b>{s:.0%}</b>  ·  {n:,}" for n, s in zip(data["Issues"], data["Share"])],
        textposition="outside", textfont=dict(color=t.TEXT, size=12), cliponaxis=False,
        customdata=data[["Share", "Still open"]].to_numpy(),
        hovertemplate="<b>%{y}</b><br>%{x} issues (%{customdata[0]:.0%})<br>%{customdata[1]} still open<extra></extra>",
    ))
    _style(fig, height=max(240, 44 * len(data) + 50), legend=False)
    fig.update_xaxes(showgrid=False, showticklabels=False, range=[0, data["Issues"].max() * 1.35], linecolor="rgba(0,0,0,0)")
    fig.update_yaxes(showgrid=False, tickfont=dict(color=t.TEXT, size=13))
    fig.update_layout(bargap=0.32)
    return fig


# --------------------------------------------------------------------------- #
# 4. Open vs closed
# --------------------------------------------------------------------------- #
def opened_vs_closed_chart(created: pd.Series, closed: pd.Series) -> go.Figure:
    fig = go.Figure()
    fig.add_bar(x=created.index, y=created.values, name="Opened (created)", marker_color=t.ORANGE,
                hovertemplate="%{x|%B %Y}<br><b>%{y}</b> opened<extra></extra>")
    fig.add_bar(x=closed.index, y=closed.values, name="Closed", marker_color=t.GREEN,
                hovertemplate="%{x|%B %Y}<br><b>%{y}</b> closed<extra></extra>")
    _style(fig, height=340, y_title="Issues")
    fig.update_layout(barmode="group", bargroupgap=0.1, hovermode="x unified")
    _month_axis(fig, created.index, compact=True)
    return fig


def backlog_chart(backlog: pd.Series) -> go.Figure:
    fig = go.Figure()
    fig.add_scatter(
        x=backlog.index, y=backlog.values, mode="lines+markers", name="Open at month end",
        line=dict(color=t.ORANGE, width=3), marker=dict(size=8, color=t.ORANGE, line=dict(color=t.SURFACE, width=2)),
        fill="tozeroy", fillcolor=t.tint(t.ORANGE, 0.12),
        hovertemplate="End of %{x|%B %Y}<br><b>%{y}</b> open issues<extra></extra>",
    )
    fig.add_annotation(x=backlog.index[-1], y=backlog.iloc[-1], text=f"<b>{backlog.iloc[-1]:,}</b>",
                       showarrow=False, yshift=16, font=dict(color=t.ORANGE, size=13))
    _style(fig, height=300, y_title="Open issues", legend=False)
    fig.update_yaxes(range=[0, max(backlog.max(), 1) * 1.25])
    _month_axis(fig, backlog.index)
    return fig


def state_donut(open_count: int, closed_count: int) -> go.Figure:
    fig = go.Figure(go.Pie(
        labels=["Open", "Closed"], values=[open_count, closed_count], hole=0.68, sort=False,
        marker=dict(colors=[t.ORANGE, t.GREEN], line=dict(color=t.SURFACE, width=3)),
        textinfo="percent", textfont=dict(color="white", size=13),
        hovertemplate="<b>%{label}</b><br>%{value} issues (%{percent})<extra></extra>",
    ))
    total = open_count + closed_count
    fig.add_annotation(text=f"<b style='font-size:24px'>{total:,}</b><br><span style='color:{t.TEXT_MUTED}'>issues</span>",
                       showarrow=False, font=dict(size=13, color=t.TEXT))
    _style(fig, height=300)
    fig.update_layout(legend=dict(orientation="h", y=-0.08, x=0.5, xanchor="center", yanchor="top"),
                      margin=dict(t=10, b=30))
    return fig


# --------------------------------------------------------------------------- #
# 5. Resolution time & workload
# --------------------------------------------------------------------------- #
def resolution_by_category_chart(data: pd.DataFrame, colors: dict[str, str]) -> go.Figure:
    data = data.sort_values("median")
    fig = go.Figure(go.Bar(
        y=data["category"], x=data["median"], orientation="h",
        marker=dict(color=[colors.get(c) for c in data["category"]]),
        customdata=data[["mean", "count"]].to_numpy(),
        text=[f"{v:.1f} d" for v in data["median"]], textposition="outside",
        textfont=dict(color=t.TEXT), cliponaxis=False,
        hovertemplate=("<b>%{y}</b><br>Median: %{x:.1f} days<br>Average: %{customdata[0]:.1f} days"
                       "<br>%{customdata[1]} closed issues<extra></extra>"),
    ))
    _style(fig, height=max(240, 44 * len(data) + 60), legend=False)
    fig.update_xaxes(showgrid=True, gridcolor=t.GRID, title_text="Median days to close",
                     title_font=dict(color=t.TEXT_MUTED, size=12), range=[0, max(data["median"].max(), 0.1) * 1.3])
    fig.update_yaxes(showgrid=False, tickfont=dict(color=t.TEXT, size=13))
    return fig


def resolution_by_month_chart(data: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    for col, name, color in (("mean", "Average", t.PURPLE), ("median", "Median", t.TEAL)):
        fig.add_scatter(
            x=data.index, y=data[col], mode="lines+markers", name=name, connectgaps=False,
            line=dict(color=color, width=2.5), marker=dict(size=8, color=color, line=dict(color=t.SURFACE, width=2)),
            customdata=data["count"].fillna(0).astype(int),
            hovertemplate=f"{name}: <b>%{{y:.1f}} days</b> (%{{customdata}} closed)<extra></extra>",
        )
    _style(fig, height=320, y_title="Days to close")
    fig.update_layout(hovermode="x unified")
    _month_axis(fig, data.index, compact=True)
    return fig


def workload_chart(workload: pd.DataFrame) -> go.Figure:
    data = workload.iloc[::-1]
    fig = go.Figure()
    fig.add_bar(y=data.index, x=data["Open now"], name="Open now", orientation="h",
                marker=dict(color=t.ORANGE, line=dict(color=t.SURFACE, width=2)),
                hovertemplate="<b>%{y}</b><br>%{x} open issues<extra></extra>")
    fig.add_bar(y=data.index, x=data["Closed in period"], name="Closed in period", orientation="h",
                marker=dict(color=t.GREEN, line=dict(color=t.SURFACE, width=2)),
                hovertemplate="<b>%{y}</b><br>%{x} closed in period<extra></extra>")
    _style(fig, height=max(260, 34 * len(data) + 80))
    fig.update_layout(barmode="stack")
    fig.update_xaxes(showgrid=True, gridcolor=t.GRID)
    fig.update_yaxes(showgrid=False, tickfont=dict(color=t.TEXT))
    return fig


# --------------------------------------------------------------------------- #
# 6. Classification quality
# --------------------------------------------------------------------------- #
def confidence_bar(counts: pd.Series) -> go.Figure:
    """One horizontal 100% bar split by confidence level."""
    total = max(int(counts.sum()), 1)
    fig = go.Figure()
    for level, n in counts.items():
        if not n:
            continue
        fig.add_bar(
            y=[""], x=[n], name=f"{level}", orientation="h",
            marker=dict(color=t.CONFIDENCE_COLORS.get(level, t.OTHERS_COLOR), line=dict(color=t.SURFACE, width=2)),
            text=f"{level} · {n / total:.0%}" if n / total >= 0.07 else "", textposition="inside",
            insidetextanchor="middle", textangle=0,
            textfont=dict(color="white", size=12),
            hovertemplate=f"<b>{level}</b> confidence<br>{n} issues ({n / total:.0%})<extra></extra>",
        )
    _style(fig, height=90, legend=False)
    fig.update_layout(barmode="stack", margin=dict(l=0, r=0, t=4, b=4), bargap=0.1)
    fig.update_xaxes(visible=False, range=[0, total])
    fig.update_yaxes(visible=False)
    return fig
