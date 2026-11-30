"""Central colour and style configuration. Every chart and UI element reads from here.

Colour meaning (never decorative):

* Blue   -> total / general activity
* Green  -> closed / success
* Orange -> open / in progress
* Red    -> needs attention
* Violet, teal, magenta, sky... -> issue categories (one fixed colour each)

The category palette was checked with a colour-vision-deficiency validator in
the stacking order below (adjacent pairs stay distinguishable for deutan /
protan / tritan readers). It deliberately avoids the status hues so a category
is never confused with "open" or "closed".
"""

from __future__ import annotations

# --- status / meaning colours ------------------------------------------------ #
BLUE = "#2563eb"        # total / general activity
BLUE_SOFT = "#eff4ff"
GREEN = "#0aac23"       # closed / success
GREEN_SOFT = "#ecfdf0"
ORANGE = "#f76707"      # open / in progress
ORANGE_SOFT = "#fff4eb"
RED = "#dc3c3d"         # attention
RED_SOFT = "#fdeeee"
PURPLE = "#6a4ce2"      # time / resolution
PURPLE_SOFT = "#f2efff"
TEAL = "#0d9488"
TEAL_SOFT = "#e9f8f6"

# --- neutrals ------------------------------------------------------------------ #
TEXT = "#0f172a"
TEXT_MUTED = "#64748b"
GRID = "#eef1f6"
AXIS = "#d5dbe5"
SURFACE = "#ffffff"
PAGE_BG = "#f4f6fb"
FONT = "Inter, 'Segoe UI', system-ui, -apple-system, Helvetica, Arial, sans-serif"

# --- categories ---------------------------------------------------------------- #
# Fixed colour per business category (same colour in every chart, table and badge).
CATEGORY_COLORS: dict[str, str] = {
    "Technical Issue": "#6a4ce2",      # violet
    "Add User To Project": "#00a896",  # teal
    "Create New Project": "#e3a008",   # gold
    "Create New User": "#e0569b",      # magenta
    "Data In": "#2f9bd6",              # sky
    "Data Out": "#8e44ad",             # purple
    "Question / How-To": "#5c7cfa",    # periwinkle
}
OTHERS_COLOR = "#9aa5b1"     # neutral grey: "Others" must never compete for attention
OVERFLOW_COLOR = "#c3cad4"
# Spare colours for categories created from scoped labels (Type::Something).
CATEGORY_PALETTE = ["#6a4ce2", "#00a896", "#e3a008", "#e0569b", "#2f9bd6", "#8e44ad", "#5c7cfa",
                    "#c2410c", "#4d7c0f", "#be185d"]

STATE_COLORS = {"opened": ORANGE, "closed": GREEN}
STATE_BADGES = {"opened": "🟠 Open", "closed": "🟢 Closed"}
CONFIDENCE_COLORS = {"High": GREEN, "Medium": BLUE, "Low": ORANGE, "None": OTHERS_COLOR}
CONFIDENCE_BADGES = {"High": "🟢 High", "Medium": "🔵 Medium", "Low": "🟠 Low", "None": "⚪ None"}


def tint(hex_color: str, alpha: float) -> str:
    """``#rrggbb`` -> ``rgba(r,g,b,alpha)``."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"


# --- global CSS --------------------------------------------------------------------- #
CSS = f"""
<style>
  @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');
  html, body, .stApp, .stMarkdown, .stText, p, h1, h2, h3, label, input, textarea, button {{ font-family: {FONT}; }}
  [data-testid="stIconMaterial"], .material-symbols-rounded {{ font-family: "Material Symbols Rounded" !important; }}
  .stApp {{ background: {PAGE_BG}; }}
  .block-container {{ padding-top: 1.4rem; padding-bottom: 3rem; max-width: 1480px; }}
  header[data-testid="stHeader"] {{ background: transparent; }}

  /* ---------- header ---------- */
  .sp-hero {{
    background: linear-gradient(120deg, #064e3b 0%, #047857 40%, #059669 75%, #0d9488 100%);
    border-radius: 20px; padding: 26px 30px; color: #fff; margin-bottom: 18px;
    box-shadow: 0 12px 32px -12px rgba(4,120,87,.55); position: relative; overflow: hidden;
  }}
  .sp-hero::after {{
    content: ""; position: absolute; right: -60px; top: -80px; width: 320px; height: 320px;
    background: radial-gradient(circle, rgba(255,255,255,.18), transparent 65%);
  }}
  .sp-hero h1 {{ color: #fff; font-size: 1.95rem; font-weight: 800; margin: 0; padding: 0; letter-spacing: -.02em; }}
  .sp-hero p.sp-sub {{ color: rgba(255,255,255,.85); margin: 4px 0 14px; font-size: 1.02rem; }}
  .sp-chips {{ display: flex; flex-wrap: wrap; gap: 8px; position: relative; z-index: 1; }}
  .sp-chip {{
    background: rgba(255,255,255,.16); border: 1px solid rgba(255,255,255,.25); color: #fff;
    padding: 5px 12px; border-radius: 999px; font-size: .82rem; font-weight: 500; white-space: nowrap;
  }}
  .sp-chip a {{ color: #fff; text-decoration: underline; }}

  /* ---------- KPI cards ---------- */
  .sp-kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 14px; margin: 4px 0 8px; }}
  .sp-kpi {{
    background: {SURFACE}; border-radius: 16px; padding: 16px 18px 14px; border: 1px solid #e7ebf3;
    box-shadow: 0 1px 2px rgba(16,24,40,.04), 0 6px 16px -10px rgba(16,24,40,.12);
    border-top: 4px solid var(--accent); position: relative;
  }}
  .sp-kpi-top {{ display: flex; align-items: center; justify-content: space-between; }}
  .sp-kpi-label {{ font-size: .74rem; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; color: {TEXT_MUTED}; }}
  .sp-kpi-icon {{
    width: 34px; height: 34px; border-radius: 10px; display: grid; place-items: center;
    background: var(--soft); font-size: 1.05rem;
  }}
  .sp-kpi-value {{ font-size: 1.95rem; font-weight: 800; color: {TEXT}; line-height: 1.15; margin-top: 6px; letter-spacing: -.02em; }}
  .sp-kpi-unit {{ font-size: 1rem; font-weight: 600; color: {TEXT_MUTED}; margin-left: 3px; }}
  .sp-kpi-foot {{ font-size: .8rem; color: {TEXT_MUTED}; margin-top: 4px; min-height: 1.2em; }}
  .sp-delta {{ font-weight: 700; padding: 1px 7px; border-radius: 999px; margin-right: 4px; font-size: .78rem; }}
  .sp-delta.good {{ color: #067a18; background: {GREEN_SOFT}; }}
  .sp-delta.bad {{ color: #b42318; background: {RED_SOFT}; }}
  .sp-delta.flat {{ color: {TEXT_MUTED}; background: #f1f4f8; }}

  /* ---------- sections / cards ---------- */
  .sp-section {{ display: flex; align-items: center; gap: 12px; margin: 26px 0 10px; }}
  .sp-section-icon {{
    width: 38px; height: 38px; border-radius: 12px; display: grid; place-items: center; font-size: 1.15rem;
    background: var(--soft); box-shadow: inset 0 0 0 1px rgba(0,0,0,.03);
  }}
  .sp-section h3 {{ margin: 0; padding: 0; font-size: 1.22rem; font-weight: 750; color: {TEXT}; }}
  .sp-section p {{ margin: 0; color: {TEXT_MUTED}; font-size: .88rem; }}
  [class*="st-key-card"] {{
    background: {SURFACE}; border-radius: 16px; padding: 16px 18px 6px; border: 1px solid #e7ebf3;
    box-shadow: 0 1px 2px rgba(16,24,40,.04), 0 6px 16px -10px rgba(16,24,40,.12);
  }}
  .sp-card-title {{ font-weight: 700; font-size: 1rem; color: {TEXT}; margin: 0 0 2px; }}
  .sp-card-sub {{ color: {TEXT_MUTED}; font-size: .83rem; margin: 0 0 4px; }}
  .sp-insight {{
    display: inline-flex; align-items: center; gap: 6px; font-size: .85rem; font-weight: 600;
    padding: 4px 12px; border-radius: 999px; margin: 2px 0 6px;
  }}

  /* ---------- category legend / badges ---------- */
  .sp-badges {{ display: flex; flex-wrap: wrap; gap: 6px; margin: 4px 0 2px; }}
  .sp-badge {{
    display: inline-flex; align-items: center; gap: 6px; padding: 3px 10px 3px 8px; border-radius: 999px;
    font-size: .78rem; font-weight: 600; color: {TEXT}; background: var(--soft); border: 1px solid var(--line);
  }}
  .sp-dot {{ width: 9px; height: 9px; border-radius: 50%; background: var(--c); display: inline-block; }}

  /* ---------- empty state ---------- */
  .sp-empty {{
    text-align: center; padding: 38px 20px; border: 2px dashed #dbe1ec; border-radius: 16px;
    background: #fbfcfe; color: {TEXT_MUTED}; margin: 6px 0 12px;
  }}
  .sp-empty .sp-empty-icon {{ font-size: 2rem; }}
  .sp-empty b {{ color: {TEXT}; display: block; margin: 6px 0 2px; font-size: 1rem; }}

  /* ---------- sidebar ---------- */
  section[data-testid="stSidebar"] {{ background: linear-gradient(180deg, #064e3b 0%, #065f46 100%); }}
  section[data-testid="stSidebar"] * {{ color: #ecfdf5; }}
  section[data-testid="stSidebar"] .sp-side-brand {{ font-weight: 800; font-size: 1.2rem; color: #fff; }}
  section[data-testid="stSidebar"] .sp-side-meta {{ font-size: .78rem; color: #a7f3d0; line-height: 1.5; }}
  section[data-testid="stSidebar"] [data-baseweb="select"] *,
  section[data-testid="stSidebar"] [data-baseweb="input"] *,
  section[data-testid="stSidebar"] input {{ color: {TEXT} !important; }}
  section[data-testid="stSidebar"] [data-baseweb="tag"] * {{ color: #fff !important; }}
  section[data-testid="stSidebar"] [data-baseweb="tag"] {{ background: #059669 !important; }}
  section[data-testid="stSidebar"] hr {{ border-color: #047857; }}
  section[data-testid="stSidebar"] .stButton button {{
    background: #047857; border: 1px solid #10b981; color: #ecfdf5;
  }}
  section[data-testid="stSidebar"] .stButton button:hover {{ border-color: #6ee7b7; color: #fff; }}

  div[data-testid="stExpander"] details {{ background: {SURFACE}; border-radius: 12px; border: 1px solid #e7ebf3; }}
</style>
"""
