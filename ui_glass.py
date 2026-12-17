"""ui_glass.py - Reusable UI helpers for Prodexa (Streamlit + CSS)."""
# Escape untrusted text before injecting into HTML snippets.
import html
# Streamlit rendering primitives for injecting styles and HTML blocks.
import streamlit as st

# Global dashboard CSS: forest-green sidebar, off-white canvas, form overrides, and card styling.
LIQUID_GLASS_CSS = """
<style>
/* Forest-Green Sidebar + Crisp Off-White Dashboard Canvas */
html, body, .stApp,
[data-testid="stAppViewContainer"],
[data-testid="stMain"] {
    background: #F4F7F5 !important;
    color: #111827 !important;
}
header[data-testid="stHeader"] {
    background: transparent !important;
}
.stMain .block-container {
    padding-top: 1.5rem !important;
    padding-bottom: 2.5rem !important;
}

/* Deep Forest-Green Sidebar */
[data-testid="stSidebar"] {
    background: linear-gradient(180deg, #134E3A 0%, #0E3B2B 100%) !important;
    border-right: 1px solid #0B2E22 !important;
    color: #FFFFFF !important;
}
[data-testid="stSidebar"] h1,
[data-testid="stSidebar"] h2,
[data-testid="stSidebar"] h3,
[data-testid="stSidebar"] p,
[data-testid="stSidebar"] span,
[data-testid="stSidebar"] label,
[data-testid="stSidebar"] .stCaption {
    color: #ECFDF5 !important;
}
[data-testid="stSidebar"] code {
    background: rgba(255, 255, 255, 0.14) !important;
    color: #FFFFFF !important;
    border-radius: 6px;
    padding: 2px 6px;
}
[data-testid="stSidebar"] [data-testid="stTextInputRootElement"],
[data-testid="stSidebar"] [data-testid="stTextInputRootElement"] > div,
[data-testid="stSidebar"] [data-baseweb="input"],
[data-testid="stSidebar"] [data-baseweb="input"] > div,
[data-testid="stSidebar"] [data-baseweb="base-input"],
[data-testid="stSidebar"] [data-baseweb="base-input"] > div,
[data-testid="stSidebar"] [data-baseweb="select"] > div,
[data-testid="stSidebar"] [data-baseweb="select"] > div > div {
    background-color: #FFFFFF !important;
    color: #111827 !important;
    border-color: rgba(255, 255, 255, 0.4) !important;
    border-radius: 8px !important;
}
[data-testid="stSidebar"] input,
[data-testid="stSidebar"] input:focus,
[data-testid="stSidebar"] input:not(:placeholder-shown) {
    background-color: #FFFFFF !important;
    color: #111827 !important;
    -webkit-text-fill-color: #111827 !important;
    caret-color: #111827 !important;
}
[data-testid="stSidebar"] input:-webkit-autofill,
[data-testid="stSidebar"] input:-webkit-autofill:focus {
    -webkit-box-shadow: 0 0 0 1000px #FFFFFF inset !important;
    box-shadow: 0 0 0 1000px #FFFFFF inset !important;
    -webkit-text-fill-color: #111827 !important;
}
[data-testid="stSidebar"] [data-baseweb="select"] span,
[data-testid="stSidebar"] [data-baseweb="select"] svg {
    color: #111827 !important;
    fill: #111827 !important;
}
[data-testid="stSidebar"] [data-testid="stTextInputRootElement"] button,
[data-testid="stSidebar"] [data-testid="stTextInputRootElement"] svg {
    color: #4B5563 !important;
    fill: #4B5563 !important;
    background: transparent !important;
}
[data-testid="stSidebar"] div.stButton > button {
    background: rgba(255, 255, 255, 0.16) !important;
    color: #FFFFFF !important;
    border: 1px solid rgba(255, 255, 255, 0.30) !important;
    border-radius: 10px !important;
}
[data-testid="stSidebar"] div.stButton > button p,
[data-testid="stSidebar"] div.stButton > button span {
    color: #FFFFFF !important;
}
[data-testid="stSidebar"] div.stButton > button:hover:not(:disabled) {
    background: rgba(255, 255, 255, 0.26) !important;
}

/* Main Area Crisp Text & White Form Fields */
.stMain h1, .stMain h2, .stMain h3, .stMain p, .stMain label, .stMain span {
    color: #111827;
}
.stMain [data-testid="stTextInputRootElement"],
.stMain [data-testid="stTextInputRootElement"] > div,
.stMain [data-testid="stNumberInput"] > div,
.stMain [data-testid="stNumberInputContainer"],
.stMain [data-testid="stNumberInputContainer"] > div,
.stMain [data-testid="stNumberInput"] [data-baseweb="input"],
.stMain [data-testid="stNumberInput"] [data-baseweb="input"] > div,
.stMain [data-baseweb="input"],
.stMain [data-baseweb="input"] > div,
.stMain [data-baseweb="base-input"],
.stMain [data-baseweb="base-input"] > div,
.stMain [data-baseweb="textarea"],
.stMain [data-baseweb="textarea"] > div,
.stMain [data-baseweb="select"] > div,
.stMain [data-baseweb="select"] > div > div {
    background-color: #FFFFFF !important;
    border-color: #CBD5E1 !important;
    border-radius: 8px !important;
    color: #111827 !important;
}
.stMain [data-testid="stNumberInput"] button,
.stMain [data-testid="stNumberInputStepDown"],
.stMain [data-testid="stNumberInputStepUp"] {
    background-color: #F8FAFC !important;
    color: #111827 !important;
    border-color: #CBD5E1 !important;
}
.stMain [data-testid="stNumberInput"] button svg {
    fill: #111827 !important;
    color: #111827 !important;
}
.stMain [data-testid="stFileUploaderDropzone"] {
    background-color: #FFFFFF !important;
    border: 1.5px dashed #94A3B8 !important;
    border-radius: 12px !important;
    color: #111827 !important;
}
.stMain [data-testid="stFileUploaderDropzone"] span,
.stMain [data-testid="stFileUploaderDropzone"] small,
.stMain [data-testid="stFileUploaderDropzone"] p {
    color: #374151 !important;
}
.stMain [data-testid="stFileUploaderDropzone"] button {
    background-color: #F1F5F9 !important;
    color: #134E3A !important;
    border: 1px solid #CBD5E1 !important;
}
.stMain [data-testid="stFileUploaderFile"] {
    background-color: #134E3A !important;
    border-radius: 8px !important;
    padding: 4px 10px !important;
    margin-top: 6px !important;
}
.stMain [data-testid="stFileUploaderFileName"],
.stMain [data-testid="stFileUploaderFileData"],
.stMain [data-testid="stFileUploaderFile"] span,
.stMain [data-testid="stFileUploaderFile"] small,
.stMain [data-testid="stFileUploaderFile"] svg {
    color: #FFFFFF !important;
    fill: #FFFFFF !important;
}
.stMain code {
    background-color: #134E3A !important;
    color: #FFFFFF !important;
    padding: 2px 6px !important;
    border-radius: 5px !important;
}
.stMain [data-testid="stAlert"],
.stMain [data-testid="stAlertContainer"] {
    background-color: #1E293B !important;
    border-radius: 10px !important;
}
.stMain [data-testid="stAlert"] p,
.stMain [data-testid="stAlert"] span,
.stMain [data-testid="stAlert"] div,
.stMain [data-testid="stAlert"] strong,
.stMain [data-testid="stAlert"] code,
.stMain [data-testid="stAlertContainer"] p,
.stMain [data-testid="stAlertContainer"] span,
.stMain [data-testid="stAlertContainer"] div,
.stMain [data-testid="stAlertContainer"] strong {
    color: #FFFFFF !important;
}
.stMain input, .stMain textarea,
.stMain input:focus, .stMain input:not(:placeholder-shown) {
    background-color: #FFFFFF !important;
    color: #111827 !important;
    -webkit-text-fill-color: #111827 !important;
    caret-color: #111827 !important;
}
.stMain input:-webkit-autofill,
.stMain input:-webkit-autofill:focus {
    -webkit-box-shadow: 0 0 0 1000px #FFFFFF inset !important;
    box-shadow: 0 0 0 1000px #FFFFFF inset !important;
    -webkit-text-fill-color: #111827 !important;
}
.stMain [data-baseweb="select"] span,
.stMain [data-baseweb="select"] svg {
    color: #111827 !important;
    fill: #111827 !important;
}
/* Dropdown menus (portal outside sidebar/main) */
[data-baseweb="popover"],
[data-baseweb="popover"] > div,
[data-baseweb="menu"],
[data-baseweb="menu"] > div,
[data-testid="stSelectboxVirtualDropdown"],
ul[role="listbox"] {
    background-color: #FFFFFF !important;
    color: #111827 !important;
    border: 1px solid #E2E8F0 !important;
}
ul[role="listbox"] li,
[role="option"],
[role="option"] div,
[role="option"] span,
[data-baseweb="menu"] li,
[data-baseweb="menu"] li div,
[data-baseweb="menu"] li span {
    background-color: #FFFFFF !important;
    color: #111827 !important;
}
ul[role="listbox"] li:hover,
[role="option"]:hover,
[role="option"]:hover div,
[role="option"]:hover span,
[data-baseweb="menu"] li:hover,
[data-baseweb="menu"] li:hover div,
[data-baseweb="menu"] li:hover span {
    background-color: #E6EFEA !important;
    color: #134E3A !important;
}

/* Visible Scrollbars (main area & sidebar) */
* {
    scrollbar-width: thin;
    scrollbar-color: #64748B #E2E8F0;
}
::-webkit-scrollbar {
    width: 10px;
    height: 10px;
}
::-webkit-scrollbar-track {
    background: #E2E8F0 !important;
    border-radius: 999px;
}
::-webkit-scrollbar-thumb {
    background: #64748B !important;
    border-radius: 999px;
    border: 2px solid #E2E8F0;
}
::-webkit-scrollbar-thumb:hover {
    background: #134E3A !important;
}
[data-testid="stSidebar"] * {
    scrollbar-color: rgba(255, 255, 255, 0.55) rgba(255, 255, 255, 0.10);
}
[data-testid="stSidebar"] ::-webkit-scrollbar-track {
    background: rgba(255, 255, 255, 0.10) !important;
}
[data-testid="stSidebar"] ::-webkit-scrollbar-thumb {
    background: rgba(255, 255, 255, 0.50) !important;
    border: 2px solid transparent;
}
[data-testid="stSidebar"] ::-webkit-scrollbar-thumb:hover {
    background: rgba(255, 255, 255, 0.78) !important;
}

/* Visible Checkboxes & Radios in Main Area */
.stMain [data-testid="stCheckbox"] [data-baseweb="checkbox"] > div:first-child,
.stMain [data-testid="stCheckbox"] span[role="checkbox"] {
    background-color: #FFFFFF !important;
    border: 2px solid #134E3A !important;
    border-radius: 4px !important;
}
.stMain [data-testid="stCheckbox"] input:checked + div,
.stMain [data-testid="stCheckbox"] [aria-checked="true"] {
    background-color: #134E3A !important;
    border-color: #134E3A !important;
}
.stMain [data-testid="stCheckbox"] input:checked + div svg,
.stMain [data-testid="stCheckbox"] [aria-checked="true"] svg {
    fill: #FFFFFF !important;
    color: #FFFFFF !important;
}
.stMain [data-testid="stRadio"] [data-baseweb="radio"] > div:first-child {
    border-color: #134E3A !important;
    background-color: #FFFFFF !important;
}
.stMain [data-testid="stRadio"] [data-baseweb="radio"] input:checked + div {
    border-color: #134E3A !important;
    background-color: #134E3A !important;
}

/* White Elevated Cards & Expanders */
.stMain [data-testid="stVerticalBlockBorderWrapper"],
.stMain [data-testid="stExpander"],
.stMain [data-testid="stExpander"] details,
.stMain [data-testid="stExpander"] summary {
    background: #FFFFFF !important;
    border: 1px solid #E2E8F0 !important;
    border-radius: 14px !important;
    box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04) !important;
    color: #111827 !important;
}

/* Top Emerald Header Banner */
.stMain .pf-hero {
    background: linear-gradient(135deg, #134E3A 0%, #166534 100%);
    border-radius: 16px;
    padding: 20px 26px;
    margin-bottom: 16px;
    box-shadow: 0 8px 24px rgba(19, 78, 58, 0.18);
    color: #FFFFFF !important;
}
.stMain .pf-hero-title {
    font-size: 1.75rem;
    font-weight: 700;
    letter-spacing: -0.02em;
    color: #FFFFFF !important;
    margin: 0 0 4px 0;
}
.stMain .pf-hero-sub,
.stMain .pf-hero-sub strong {
    color: #FFFFFF !important;
    font-size: 0.95rem;
    margin: 0;
}
.stMain .pf-badge {
    display: inline-block;
    font-size: 0.70rem;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: #FFFFFF !important;
    background: rgba(255, 255, 255, 0.16);
    border: 1px solid rgba(255, 255, 255, 0.25);
    border-radius: 999px;
    padding: 3px 10px;
    margin-bottom: 8px;
}

/* 2x2 Tinted Stat Cards (matching reference dashboard) */
.pf-stat-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 14px;
    margin-bottom: 16px;
}
.pf-stat-card {
    border-radius: 14px;
    padding: 16px 20px;
    border: 1px solid rgba(15, 23, 42, 0.06);
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.03);
}
.pf-stat-0 { background: #E6EFEA; }
.pf-stat-1 { background: #DCFCE7; }
.pf-stat-2 { background: #FEF3C7; }
.pf-stat-3 { background: #FCE7E7; }
.pf-stat-label {
    font-size: 0.84rem;
    font-weight: 600;
    color: #374151;
    margin-bottom: 6px;
}
.pf-stat-value {
    font-size: 1.65rem;
    font-weight: 750;
    color: #111827;
    word-break: break-word;
}

/* Primary Forest-Green Action Buttons */
.stMain div.stButton > button[kind="primary"],
.stMain div.stFormSubmitButton > button[kind="primary"] {
    background: #134E3A !important;
    color: #FFFFFF !important;
    border: none !important;
    border-radius: 10px !important;
    font-weight: 650 !important;
    min-height: 44px;
    box-shadow: 0 4px 12px rgba(19, 78, 58, 0.20);
    transition: background 0.16s ease, transform 0.16s ease !important;
}
.stMain div.stButton > button[kind="primary"] p,
.stMain div.stButton > button[kind="primary"] span {
    color: #FFFFFF !important;
}
.stMain div.stButton > button[kind="primary"]:hover:not(:disabled) {
    background: #0E3B2B !important;
    transform: translateY(-1px);
}
.stMain div.stButton > button:not([kind="primary"]) {
    background: #FFFFFF !important;
    color: #134E3A !important;
    border: 1px solid #CBD5E1 !important;
    border-radius: 10px !important;
}

/* Sidebar Vertical Step-by-Step Automation Control */
.pf-stepper-wrap {
    background: rgba(255, 255, 255, 0.08);
    border: 1px solid rgba(255, 255, 255, 0.16);
    border-radius: 12px;
    padding: 12px;
    margin: 6px 0 12px 0;
}
.pf-stepper-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    margin-bottom: 10px;
}
.pf-stepper-title {
    font-size: 0.88rem;
    font-weight: 700;
    letter-spacing: 0.02em;
    color: #FFFFFF;
}
.pf-status-pill {
    font-size: 0.70rem;
    font-weight: 650;
    padding: 2px 8px;
    border-radius: 999px;
    background: rgba(167, 243, 208, 0.22);
    color: #A7F3D0;
    border: 1px solid rgba(167, 243, 208, 0.35);
    white-space: nowrap;
}
.pf-stepper {
    display: flex;
    flex-direction: column;
    gap: 6px;
}
.pf-step {
    padding: 8px 10px;
    border-radius: 8px;
    font-size: 0.80rem;
    font-weight: 600;
    border: 1px solid rgba(255, 255, 255, 0.10);
    background: rgba(255, 255, 255, 0.04);
    color: rgba(236, 253, 245, 0.72);
}
.pf-step-done {
    border-color: rgba(134, 239, 172, 0.45);
    background: rgba(34, 197, 94, 0.18);
    color: #DCFCE7;
}
.pf-step-active {
    border-color: rgba(255, 255, 255, 0.55);
    background: rgba(255, 255, 255, 0.18);
    color: #FFFFFF;
}

/* Section Header Banner */
.pf-section-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
    margin: 18px 0 10px 0;
    padding-bottom: 8px;
    border-bottom: 1px solid #E2E8F0;
}
.pf-section-title {
    font-size: 1.25rem;
    font-weight: 700;
    color: #111827;
    margin: 0;
}
.pf-section-sub {
    font-size: 0.85rem;
    color: #4B5563;
}

/* Mobile responsiveness */
@media (max-width: 768px) {
    .pf-hero {
        padding: 16px 16px;
        border-radius: 12px;
    }
    .pf-hero-title {
        font-size: 1.4rem;
    }
    .pf-stat-grid {
        grid-template-columns: 1fr;
    }
    .pf-step {
        flex: 1 1 140px;
        font-size: 0.76rem;
        padding: 8px 10px;
    }
    div.stButton > button,
    div.stFormSubmitButton > button {
        min-height: 44px;
    }
}
</style>
"""


def inject_glass_css() -> None:
    """Inject the main dashboard theme CSS so the workspace uses the custom glass/forest layout."""
    # Render the raw <style> block into the Streamlit page; unsafe_allow_html is required for <style> tags.
    st.markdown(LIQUID_GLASS_CSS, unsafe_allow_html=True)


# Login screen CSS: white backdrop, centered teal card, crisp white labels, and high-contrast inputs.
LOGIN_CSS = """
<style>
/* Full white backdrop + centered blue login box (laptop & mobile) */
html, body, .stApp,
[data-testid="stAppViewContainer"],
[data-testid="stMain"] {
    background: #FFFFFF !important;
    color: #FFFFFF !important;
}
header[data-testid="stHeader"] {
    background: transparent !important;
}
.block-container {
    padding-top: 3.2rem !important;
    padding-bottom: 2rem !important;
}
.st-key-login_box,
[data-testid="stVerticalBlockBorderWrapper"] {
    background: linear-gradient(160deg, #007A9F 0%, #006C91 100%) !important;
    border: 1px solid #005F80 !important;
    border-radius: 16px !important;
    padding: 28px 30px 30px 30px !important;
    box-shadow: 0 18px 44px rgba(0, 95, 128, 0.28) !important;
    color: #FFFFFF !important;
}
.pf-login-brand {
    text-align: center;
    font-size: 0.80rem;
    font-weight: 700;
    letter-spacing: 0.10em;
    text-transform: uppercase;
    color: #E0F2FE;
    margin-bottom: 4px;
}
.pf-login-title {
    text-align: center;
    font-size: 2rem;
    font-weight: 650;
    color: #FFFFFF;
    margin: 0 0 18px 0;
}
.pf-login-foot {
    text-align: center;
    font-size: 0.82rem;
    color: #E0F2FE;
    margin-top: 14px;
    line-height: 1.5;
}
/* Crisp white labels on the blue box, dark text inside white input fields (even after typing/autofill) */
.st-key-login_box label,
.st-key-login_box p,
.st-key-login_box span,
[data-testid="stVerticalBlockBorderWrapper"] label,
[data-testid="stVerticalBlockBorderWrapper"] p,
[data-testid="stVerticalBlockBorderWrapper"] span {
    color: #FFFFFF !important;
}
.st-key-login_box [data-testid="stTextInputRootElement"],
.st-key-login_box [data-testid="stTextInputRootElement"] > div,
.st-key-login_box [data-baseweb="input"],
.st-key-login_box [data-baseweb="input"] > div,
.st-key-login_box [data-baseweb="base-input"],
.st-key-login_box [data-baseweb="base-input"] > div,
[data-testid="stVerticalBlockBorderWrapper"] [data-testid="stTextInputRootElement"],
[data-testid="stVerticalBlockBorderWrapper"] [data-testid="stTextInputRootElement"] > div,
[data-testid="stVerticalBlockBorderWrapper"] [data-baseweb="input"],
[data-testid="stVerticalBlockBorderWrapper"] [data-baseweb="base-input"] {
    background-color: #FFFFFF !important;
    border-color: rgba(255, 255, 255, 0.85) !important;
    border-radius: 8px !important;
}
.st-key-login_box input,
.st-key-login_box input:focus,
.st-key-login_box input:active,
.st-key-login_box input:not(:placeholder-shown),
[data-testid="stVerticalBlockBorderWrapper"] input,
[data-testid="stVerticalBlockBorderWrapper"] input:focus,
[data-testid="stVerticalBlockBorderWrapper"] input:not(:placeholder-shown) {
    background-color: #FFFFFF !important;
    color: #111827 !important;
    -webkit-text-fill-color: #111827 !important;
    caret-color: #111827 !important;
}
.st-key-login_box input:-webkit-autofill,
.st-key-login_box input:-webkit-autofill:hover,
.st-key-login_box input:-webkit-autofill:focus,
[data-testid="stVerticalBlockBorderWrapper"] input:-webkit-autofill,
[data-testid="stVerticalBlockBorderWrapper"] input:-webkit-autofill:focus {
    -webkit-box-shadow: 0 0 0 1000px #FFFFFF inset !important;
    box-shadow: 0 0 0 1000px #FFFFFF inset !important;
    -webkit-text-fill-color: #111827 !important;
    caret-color: #111827 !important;
}
.st-key-login_box [data-testid="stTextInputRootElement"] button,
.st-key-login_box [data-testid="stTextInputRootElement"] svg {
    color: #4B5563 !important;
    fill: #4B5563 !important;
    background: transparent !important;
}
.st-key-login_box input::placeholder,
[data-testid="stVerticalBlockBorderWrapper"] input::placeholder {
    color: #6B7280 !important;
    -webkit-text-fill-color: #6B7280 !important;
}
.st-key-login_box [data-testid="stTextInputRootElement"]:focus-within,
.st-key-login_box [data-baseweb="input"]:focus-within,
.st-key-login_box [data-baseweb="base-input"]:focus-within,
[data-testid="stVerticalBlockBorderWrapper"] [data-baseweb="input"]:focus-within,
[data-testid="stVerticalBlockBorderWrapper"] [data-baseweb="base-input"]:focus-within {
    border-color: #FFFFFF !important;
    box-shadow: 0 0 0 3px rgba(255, 255, 255, 0.28) !important;
}
/* Visible Show Password checkbox on the blue login box */
.st-key-login_box [data-testid="stCheckbox"] [data-baseweb="checkbox"] > div:first-child,
.st-key-login_box [data-testid="stCheckbox"] span[role="checkbox"] {
    background-color: #FFFFFF !important;
    border: 2px solid #FFFFFF !important;
    border-radius: 4px !important;
}
.st-key-login_box [data-testid="stCheckbox"] input:checked + div svg,
.st-key-login_box [data-testid="stCheckbox"] [aria-checked="true"] svg {
    fill: #006C91 !important;
    color: #006C91 !important;
}
/* White full-width SIGN IN button with teal text on the blue box */
.st-key-login_box div.stButton > button[kind="primary"],
[data-testid="stVerticalBlockBorderWrapper"] div.stButton > button[kind="primary"] {
    background: #FFFFFF !important;
    color: #006C91 !important;
    border: none !important;
    border-radius: 8px !important;
    min-height: 46px !important;
    font-weight: 700 !important;
    letter-spacing: 0.05em !important;
    box-shadow: 0 6px 18px rgba(0, 32, 48, 0.22) !important;
}
.st-key-login_box div.stButton > button[kind="primary"] p,
.st-key-login_box div.stButton > button[kind="primary"] span,
[data-testid="stVerticalBlockBorderWrapper"] div.stButton > button[kind="primary"] p,
[data-testid="stVerticalBlockBorderWrapper"] div.stButton > button[kind="primary"] span {
    color: #006C91 !important;
}
.st-key-login_box div.stButton > button[kind="primary"]:hover:not(:disabled),
[data-testid="stVerticalBlockBorderWrapper"] div.stButton > button[kind="primary"]:hover:not(:disabled) {
    background: #F0F9FF !important;
}
@media (max-width: 768px) {
    .block-container {
        padding-top: 1.5rem !important;
        padding-left: 1rem !important;
        padding-right: 1rem !important;
    }
    .st-key-login_box,
    [data-testid="stVerticalBlockBorderWrapper"] {
        padding: 20px 18px 22px 18px !important;
    }
    .pf-login-title {
        font-size: 1.7rem;
    }
}
</style>
"""


def inject_login_css() -> None:
    """Inject the login-page CSS so the sign-in screen renders with a centered teal card."""
    # Render the login <style> block into the Streamlit page before drawing the login form.
    st.markdown(LOGIN_CSS, unsafe_allow_html=True)


def render_login_hero() -> None:
    """Render the branded hero banner for the login view to introduce Prodexa's capabilities."""
    # Emit the static hero markup with feature pills; no user input is interpolated here.
    st.markdown(
        """
        <div class="pf-hero" style="text-align:center;">
            <div class="pf-badge">Seller Automation Suite</div>
            <div class="pf-hero-title">◆ Prodexa</div>
            <p class="pf-hero-sub">Extract catalogues with AI, match supplier prices, generate room scenes, and upload to HinchMart.</p>
            <div class="pf-pill-row">
                <span class="pf-pill">AI Catalogue Reader</span>
                <span class="pf-pill">Supplier Price Match</span>
                <span class="pf-pill">Room Scene Generator</span>
                <span class="pf-pill">Automated Upload</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_hero(seller_email: str) -> None:
    """Render the top dashboard banner greeting the signed-in seller by their email username."""
    # Derive a friendly display name from the local part of the email, falling back to 'Seller'.
    raw_name = (seller_email or '').split('@')[0].strip() or seller_email or 'Seller'
    # Escape the derived name to prevent HTML injection in the banner markup.
    safe_name = html.escape(raw_name)
    # Render the emerald hero banner with the escaped seller greeting.
    st.markdown(
        f"""
        <div class="pf-hero">
            <div class="pf-badge">Automation Workspace</div>
            <div class="pf-hero-title">Dashboard</div>
            <p class="pf-hero-sub">Welcome back, <strong>{safe_name}</strong>! How can I assist you today?</p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_stat_cards(stats: list[tuple[str, str]]) -> None:
    """Render a 2x2 grid of tinted KPI stat cards to summarize current session progress."""
    # Build each card HTML snippet, cycling through the 4 palette classes (pf-stat-0..3) and escaping text.
    cards = [
        f'<div class="pf-stat-card pf-stat-{idx % 4}">'
        f'<div class="pf-stat-label">{html.escape(label)}</div>'
        f'<div class="pf-stat-value">{html.escape(str(value))}</div>'
        f'</div>'
        for idx, (label, value) in enumerate(stats)
    ]
    # Wrap all cards in the CSS grid container so they align in a 2-column layout.
    st.markdown(f'<div class="pf-stat-grid">{"".join(cards)}</div>', unsafe_allow_html=True)


def render_section_header(title: str, subtitle: str = '') -> None:
    """Render a standardized section header with an optional right-aligned subtitle."""
    # Only emit the subtitle span when non-empty so spacing stays clean when omitted.
    sub_html = f'<span class="pf-section-sub">{html.escape(subtitle)}</span>' if subtitle else ''
    # Render the flex header row with escaped title and optional subtitle.
    st.markdown(
        f'<div class="pf-section-head">'
        f'<div class="pf-section-title">{html.escape(title)}</div>'
        f'{sub_html}'
        f'</div>',
        unsafe_allow_html=True,
    )


def render_stepper(steps: list[tuple[str, str]]) -> None:
    """Render the sidebar workflow stepper so the seller sees which pipeline stages are done or active.

    steps: [(label, state)] where state is 'done' | 'active' | 'pending'.
    """
    # Accumulate HTML divs for each numbered step in order.
    items = []
    for idx, (label, state) in enumerate(steps, 1):
        # Choose the CSS modifier class matching the step's state.
        cls = 'pf-step pf-step-done' if state == 'done' else ('pf-step pf-step-active' if state == 'active' else 'pf-step')
        # Pick a visual status glyph matching the step's state.
        icon = '✓' if state == 'done' else ('●' if state == 'active' else '○')
        # Append the escaped step row.
        items.append(f'<div class="{cls}">{icon} {idx}. {html.escape(label)}</div>')
    # Determine overall completion badge text from whether every step is marked done.
    all_done = all(s == 'done' for _, s in steps)
    pill = 'Completed' if all_done else 'Ready to run'
    # Render the sidebar stepper container with header status pill and step list.
    st.markdown(
        f'<div class="pf-stepper-wrap">'
        f'<div class="pf-stepper-head"><span class="pf-stepper-title">Automation Control</span>'
        f'<span class="pf-status-pill">{pill}</span></div>'
        f'<div class="pf-stepper">{"".join(items)}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )
