"""ui_glass.py - Reusable Black Liquid Glass UI helpers for ProductFlow (Streamlit + CSS)."""
import html
import streamlit as st

LIQUID_GLASS_CSS = """
<style>
/* Black Liquid Glass Canvas */
.stApp {
    background:
        radial-gradient(950px 520px at 12% -6%, rgba(255, 255, 255, 0.06), transparent 60%),
        radial-gradient(820px 460px at 88% 8%, rgba(212, 212, 216, 0.05), transparent 58%),
        #080808;
    color: #FFFFFF;
}

/* Black Translucent Glass Sidebar */
[data-testid="stSidebar"] {
    background: rgba(17, 17, 17, 0.78) !important;
    backdrop-filter: blur(18px) saturate(120%);
    -webkit-backdrop-filter: blur(18px) saturate(120%);
    border-right: 1px solid rgba(255, 255, 255, 0.14);
}

/* Glass Cards & Containers */
[data-testid="stVerticalBlockBorderWrapper"] {
    background: rgba(255, 255, 255, 0.06) !important;
    backdrop-filter: blur(16px) saturate(120%);
    -webkit-backdrop-filter: blur(16px) saturate(120%);
    border: 1px solid rgba(255, 255, 255, 0.14) !important;
    border-radius: 18px !important;
    box-shadow: 0 12px 36px rgba(0, 0, 0, 0.45), inset 0 1px 0 rgba(255, 255, 255, 0.12);
    transition: transform 0.2s ease, border-color 0.2s ease;
}

[data-testid="stVerticalBlockBorderWrapper"]:hover {
    border-color: rgba(212, 212, 216, 0.34) !important;
}

/* Hero Welcome Banner */
.pf-hero {
    background: linear-gradient(145deg, rgba(255, 255, 255, 0.09), rgba(255, 255, 255, 0.03));
    backdrop-filter: blur(20px) saturate(130%);
    -webkit-backdrop-filter: blur(20px) saturate(130%);
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 22px;
    padding: 26px 30px;
    margin-bottom: 18px;
    box-shadow: 0 18px 44px rgba(0, 0, 0, 0.48), inset 0 1px 0 rgba(255, 255, 255, 0.16);
}

.pf-hero-title {
    font-size: 2rem;
    font-weight: 750;
    letter-spacing: -0.02em;
    background: linear-gradient(90deg, #FFFFFF 0%, #D4D4D8 65%, #A1A1AA 100%);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
    margin: 0 0 6px 0;
}

.pf-hero-sub {
    color: #A1A1AA;
    font-size: 1.02rem;
    margin: 0;
}

/* Glass Stat Cards */
.pf-stat-card {
    background: rgba(255, 255, 255, 0.06);
    backdrop-filter: blur(14px);
    -webkit-backdrop-filter: blur(14px);
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 16px;
    padding: 14px 18px;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
}
.pf-stat-label {
    font-size: 0.78rem;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: #A1A1AA;
    margin-bottom: 4px;
}
.pf-stat-value {
    font-size: 1.45rem;
    font-weight: 700;
    color: #FFFFFF;
}

/* Primary Black/Silver Gradient Action Button */
div.stButton > button[kind="primary"],
div.stFormSubmitButton > button[kind="primary"] {
    background: linear-gradient(135deg, #262626 0%, #3F3F46 50%, #52525B 100%) !important;
    color: #FFFFFF !important;
    border: 1px solid rgba(212, 212, 216, 0.35) !important;
    border-radius: 14px !important;
    font-weight: 650 !important;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45), inset 0 1px 0 rgba(255, 255, 255, 0.18);
    transition: transform 0.16s ease, box-shadow 0.16s ease, border-color 0.16s ease !important;
}
div.stButton > button[kind="primary"]:hover:not(:disabled),
div.stFormSubmitButton > button[kind="primary"]:hover:not(:disabled) {
    transform: translateY(-1px);
    border-color: rgba(255, 255, 255, 0.55) !important;
    box-shadow: 0 12px 28px rgba(0, 0, 0, 0.55);
}

/* Stepper Pills */
.pf-stepper {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin: 10px 0 18px 0;
}
.pf-step {
    flex: 1 1 120px;
    padding: 9px 12px;
    border-radius: 12px;
    font-size: 0.80rem;
    font-weight: 600;
    border: 1px solid rgba(255, 255, 255, 0.14);
    background: rgba(255, 255, 255, 0.04);
    color: #A1A1AA;
}
.pf-step-done {
    border-color: rgba(34, 197, 94, 0.45);
    background: rgba(34, 197, 94, 0.12);
    color: #22C55E;
}
.pf-step-active {
    border-color: rgba(212, 212, 216, 0.55);
    background: rgba(255, 255, 255, 0.10);
    color: #FFFFFF;
}
</style>
"""


def inject_glass_css() -> None:
    st.markdown(LIQUID_GLASS_CSS, unsafe_allow_html=True)


def render_login_hero() -> None:
    st.markdown(
        """
        <div class="pf-hero" style="text-align:center;">
            <div class="pf-hero-title">◆ ProductFlow</div>
            <p class="pf-hero-sub">Welcome to ProductFlow · Your intelligent product automation workspace.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_hero(seller_email: str) -> None:
    safe_email = html.escape(seller_email or '')
    st.markdown(
        f"""
        <div class="pf-hero">
            <div class="pf-hero-title">Welcome to ProductFlow</div>
            <p class="pf-hero-sub">Your intelligent product automation workspace · Signed in as <strong>{safe_email}</strong></p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_stat_cards(stats: list[tuple[str, str]]) -> None:
    cols = st.columns(len(stats))
    for col, (label, value) in zip(cols, stats):
        col.markdown(
            f'<div class="pf-stat-card">'
            f'<div class="pf-stat-label">{html.escape(label)}</div>'
            f'<div class="pf-stat-value">{html.escape(str(value))}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )


def render_stepper(steps: list[tuple[str, str]]) -> None:
    """steps: [(label, state)] where state is 'done' | 'active' | 'pending'."""
    items = []
    for idx, (label, state) in enumerate(steps, 1):
        cls = 'pf-step pf-step-done' if state == 'done' else ('pf-step pf-step-active' if state == 'active' else 'pf-step')
        icon = '✓' if state == 'done' else ('●' if state == 'active' else '○')
        items.append(f'<div class="{cls}">{icon} {idx}. {html.escape(label)}</div>')
    st.markdown(f'<div class="pf-stepper">{"".join(items)}</div>', unsafe_allow_html=True)
