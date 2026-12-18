"""ui_glass.py - Reusable UI helpers & theme for Product Automation (Streamlit + CSS)."""
import html
import streamlit as st

LIQUID_GLASS_CSS = """
<style>
/* Crisp Off-White Canvas + Forest-Green Sidebar Theme */
html, body, .stApp,
[data-testid="stAppViewContainer"],
[data-testid="stMain"] {
    background: #F6F9F7 !important;
    color: #111827 !important;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}
header[data-testid="stHeader"] {
    background: transparent !important;
}
.stMain .block-container {
    padding-top: 1.25rem !important;
    padding-bottom: 2.5rem !important;
    max-width: 1280px !important;
}

/* Deep Forest-Green Sidebar */
[data-testid="stSidebar"] {
    background: linear-gradient(180deg, #134E3A 0%, #0D3B2C 100%) !important;
    border-right: 1px solid #0B2E22 !important;
    color: #FFFFFF !important;
}
[data-testid="stSidebar"] [data-testid="stSidebarContent"] {
    padding-top: 1.2rem !important;
    padding-left: 0.9rem !important;
    padding-right: 0.9rem !important;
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

/* Sidebar Brand Header */
.pa-sidebar-brand {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 6px 6px 20px 6px;
    margin-bottom: 8px;
}
.pa-brand-icon {
    width: 40px;
    height: 40px;
    border-radius: 10px;
    background: #FFFFFF;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.14);
}
.pa-brand-text {
    font-size: 1.08rem;
    font-weight: 700;
    line-height: 1.2;
    color: #FFFFFF;
    letter-spacing: -0.01em;
}

/* Sidebar Navigation Buttons (active = kind="primary", inactive = kind="secondary") */
[data-testid="stSidebar"] div.stButton > button {
    justify-content: flex-start !important;
    text-align: left !important;
    border-radius: 10px !important;
    padding: 0.55rem 0.85rem !important;
    font-weight: 500 !important;
    font-size: 0.93rem !important;
    min-height: 42px !important;
    transition: background 0.15s ease, color 0.15s ease !important;
}
[data-testid="stSidebar"] div.stButton > button[kind="primary"] {
    background: #2B6B54 !important;
    color: #FFFFFF !important;
    border: 1px solid rgba(255, 255, 255, 0.14) !important;
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.12) !important;
    font-weight: 600 !important;
}
[data-testid="stSidebar"] div.stButton > button[kind="secondary"] {
    background: transparent !important;
    color: #D1E7DD !important;
    border: 1px solid transparent !important;
}
[data-testid="stSidebar"] div.stButton > button[kind="secondary"]:hover:not(:disabled) {
    background: rgba(255, 255, 255, 0.10) !important;
    color: #FFFFFF !important;
}
[data-testid="stSidebar"] div.stButton > button p,
[data-testid="stSidebar"] div.stButton > button span {
    color: inherit !important;
}
[data-testid="stSidebar"] hr {
    border-color: rgba(255, 255, 255, 0.14) !important;
    margin: 14px 0 !important;
}

/* Sidebar Form Controls */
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
    border-color: #DCE3DE !important;
    border-radius: 10px !important;
    color: #111827 !important;
}
.stMain [data-testid="stNumberInput"] button,
.stMain [data-testid="stNumberInputStepDown"],
.stMain [data-testid="stNumberInputStepUp"] {
    background-color: #F8FAFC !important;
    color: #111827 !important;
    border-color: #DCE3DE !important;
}
.stMain [data-testid="stNumberInput"] button svg {
    fill: #111827 !important;
    color: #111827 !important;
}
.stMain [data-testid="stFileUploaderDropzone"] {
    background-color: #FAFDFB !important;
    border: 1.5px dashed #B9C8BE !important;
    border-radius: 14px !important;
    padding: 1.4rem 1rem !important;
    color: #111827 !important;
}
.stMain [data-testid="stFileUploaderDropzone"] span,
.stMain [data-testid="stFileUploaderDropzone"] small,
.stMain [data-testid="stFileUploaderDropzone"] p {
    color: #374151 !important;
}
.stMain [data-testid="stFileUploaderDropzone"] button {
    background-color: #FFFFFF !important;
    color: #134E3A !important;
    border: 1px solid #134E3A !important;
    border-radius: 8px !important;
    font-weight: 600 !important;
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
    background-color: #E8F5EE !important;
    color: #134E3A !important;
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
    background-color: #E8F5EE !important;
    color: #134E3A !important;
}

/* Visible Scrollbars */
* {
    scrollbar-width: thin;
    scrollbar-color: #94A3B8 #E8ECEA;
}
::-webkit-scrollbar {
    width: 9px;
    height: 9px;
}
::-webkit-scrollbar-track {
    background: #E8ECEA !important;
    border-radius: 999px;
}
::-webkit-scrollbar-thumb {
    background: #94A3B8 !important;
    border-radius: 999px;
}
::-webkit-scrollbar-thumb:hover {
    background: #134E3A !important;
}

/* Visible radios in the main area */
.stMain [data-testid="stRadio"] [data-baseweb="radio"] > div:first-child {
    border-color: #134E3A !important;
    background-color: #FFFFFF !important;
}
.stMain [data-testid="stRadio"] [data-baseweb="radio"] input:checked + div {
    border-color: #134E3A !important;
    background-color: #134E3A !important;
}

/* Elevated White Cards & Expanders */
.stMain [data-testid="stVerticalBlockBorderWrapper"],
.stMain [data-testid="stExpander"],
.stMain [data-testid="stExpander"] details,
.stMain [data-testid="stExpander"] summary {
    background: #FFFFFF !important;
    border: 1px solid #E5EBE7 !important;
    border-radius: 14px !important;
    box-shadow: 0 2px 10px rgba(15, 35, 25, 0.03) !important;
    color: #111827 !important;
}

/* Mint-tinted Secondary Card ("You can also use:") */
.stMain .st-key-alt_sources_card [data-testid="stVerticalBlockBorderWrapper"],
.stMain .st-key-alt_sources_card {
    background: #EAF6EF !important;
    border: 1px solid #D3EBDC !important;
    border-radius: 14px !important;
}

/* Top Welcome Hero (Light Canvas + Right Illustration) */
.pa-welcome-hero {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 24px;
    padding: 8px 4px 16px 4px;
}
.pa-welcome-title {
    font-size: 2.05rem;
    font-weight: 750;
    letter-spacing: -0.025em;
    color: #111827;
    margin: 0 0 6px 0;
}
.pa-welcome-sub {
    font-size: 1.02rem;
    color: #4B5563;
    margin: 0;
}
.pa-welcome-illus {
    flex-shrink: 0;
}

/* 4-Column Horizontal KPI Stat Cards */
.pa-kpi-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 14px;
    margin-bottom: 18px;
}
.pa-kpi-card {
    background: #FFFFFF;
    border: 1px solid #E5EBE7;
    border-radius: 14px;
    padding: 16px 18px;
    display: flex;
    align-items: center;
    gap: 14px;
    box-shadow: 0 2px 8px rgba(15, 35, 25, 0.03);
}
.pa-kpi-icon {
    width: 44px;
    height: 44px;
    border-radius: 12px;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
}
.pa-kpi-icon-green { background: #E8F5EE; color: #16A34A; }
.pa-kpi-icon-blue  { background: #EFF6FF; color: #2563EB; }
.pa-kpi-icon-amber { background: #FEF3C7; color: #D97706; }
.pa-kpi-body { min-width: 0; }
.pa-kpi-label {
    font-size: 0.82rem;
    font-weight: 500;
    color: #6B7280;
    margin-bottom: 3px;
}
.pa-kpi-val-row {
    display: flex;
    align-items: baseline;
    gap: 8px;
    flex-wrap: wrap;
}
.pa-kpi-value {
    font-size: 1.55rem;
    font-weight: 750;
    color: #111827;
    line-height: 1.15;
}
.pa-kpi-trend {
    font-size: 0.78rem;
    font-weight: 650;
    color: #16A34A;
}

/* Recent Activity List */
.pa-card-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 12px;
}
.pa-card-title {
    font-size: 1.08rem;
    font-weight: 700;
    color: #111827;
    margin: 0;
}
.pa-activity-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 10px 0;
    border-bottom: 1px solid #F1F5F3;
}
.pa-activity-row:last-child { border-bottom: none; padding-bottom: 2px; }
.pa-activity-left {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
}
.pa-activity-dot {
    width: 22px;
    height: 22px;
    border-radius: 999px;
    background: #16A34A;
    color: #FFFFFF;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 0.72rem;
    font-weight: 700;
    flex-shrink: 0;
}
.pa-activity-text {
    font-size: 0.90rem;
    color: #1F2937;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.pa-activity-time {
    font-size: 0.80rem;
    color: #6B7280;
    white-space: nowrap;
    flex-shrink: 0;
}

/* Supported Sources Grid */
.pa-sources-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 10px;
    margin: 10px 0 16px 0;
}
.pa-source-tile {
    background: #F8FAF9;
    border: 1px solid #E5EBE7;
    border-radius: 12px;
    padding: 14px 8px;
    text-align: center;
}
.pa-source-badge {
    width: 40px;
    height: 40px;
    border-radius: 10px;
    margin: 0 auto 8px auto;
    display: flex;
    align-items: center;
    justify-content: center;
    font-weight: 750;
    font-size: 0.74rem;
}
.pa-src-pdf { background: #FEE2E2; color: #DC2626; }
.pa-src-img { background: #DBEAFE; color: #2563EB; }
.pa-src-api { background: #EDE9FE; color: #7C3AED; }
.pa-src-csv { background: #DCFCE7; color: #16A34A; }
.pa-source-label {
    font-size: 0.82rem;
    font-weight: 600;
    color: #374151;
}

/* 4-Step Horizontal Wizard Stepper */
.pa-wizard-stepper {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    position: relative;
    margin: 14px 0 22px 0;
    padding: 0 12px;
}
.pa-wizard-line {
    position: absolute;
    top: 16px;
    left: 10%;
    right: 10%;
    height: 2px;
    background: #D1DDD6;
    z-index: 0;
}
.pa-wizard-step {
    position: relative;
    z-index: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 6px;
    flex: 1;
}
.pa-wizard-circle {
    width: 32px;
    height: 32px;
    border-radius: 999px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 0.85rem;
    font-weight: 700;
    background: #E5E7EB;
    color: #6B7280;
    border: 3px solid #F6F9F7;
}
.pa-wizard-step.is-active .pa-wizard-circle {
    background: #134E3A;
    color: #FFFFFF;
}
.pa-wizard-step.is-done .pa-wizard-circle {
    background: #16A34A;
    color: #FFFFFF;
}
.pa-wizard-label {
    font-size: 0.82rem;
    font-weight: 600;
    color: #6B7280;
    text-align: center;
}
.pa-wizard-step.is-active .pa-wizard-label,
.pa-wizard-step.is-done .pa-wizard-label {
    color: #111827;
}

/* Mint Alt-Sources Option Cards */
.pa-alt-title {
    font-size: 0.95rem;
    font-weight: 700;
    color: #134E3A;
    margin-bottom: 10px;
}
.pa-alt-item {
    display: flex;
    align-items: flex-start;
    gap: 12px;
    background: #FFFFFF;
    border: 1px solid #DCEBE2;
    border-radius: 10px;
    padding: 11px 12px;
    margin-bottom: 10px;
}
.pa-alt-item:last-child { margin-bottom: 0; }
.pa-alt-icon {
    width: 34px;
    height: 34px;
    border-radius: 8px;
    background: #E8F5EE;
    color: #134E3A;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
}
.pa-alt-name {
    font-size: 0.90rem;
    font-weight: 700;
    color: #111827;
}
.pa-alt-desc {
    font-size: 0.79rem;
    color: #6B7280;
    line-height: 1.35;
}

/* Review Product Data Card */
.pa-features-box {
    background: #F6FBF8;
    border: 1px solid #DCEBE2;
    border-radius: 12px;
    padding: 12px 14px;
    margin-top: 10px;
}
.pa-features-pill {
    display: inline-block;
    background: #134E3A;
    color: #FFFFFF;
    font-size: 0.80rem;
    font-weight: 700;
    padding: 4px 12px;
    border-radius: 8px;
    margin-bottom: 10px;
}
.pa-feature-row {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 0.86rem;
    color: #1F2937;
    padding: 4px 0;
}
.pa-detail-grid {
    display: grid;
    grid-template-columns: 110px 1fr;
    gap: 6px 12px;
    font-size: 0.88rem;
    padding-bottom: 10px;
    border-bottom: 1px solid #EEF2EF;
    margin-bottom: 10px;
}
.pa-detail-k { color: #6B7280; font-weight: 500; }
.pa-detail-v { color: #111827; font-weight: 600; }
.pa-specs-2col {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 6px 20px;
    font-size: 0.84rem;
}
.pa-spec-pair {
    display: flex;
    justify-content: space-between;
    gap: 8px;
    padding: 3px 0;
}

/* Completion Celebration Card */
.pa-complete-wrap {
    background: linear-gradient(135deg, #F0FDF6 0%, #FFFFFF 35%, #FFFFFF 65%, #ECFDF5 100%);
    border: 1px solid #D3EBDC;
    border-radius: 18px;
    padding: 36px 28px 28px 28px;
    text-align: center;
    box-shadow: 0 8px 26px rgba(19, 78, 58, 0.06);
    margin: 10px 0 18px 0;
}
.pa-complete-check {
    width: 68px;
    height: 68px;
    border-radius: 999px;
    background: #16A34A;
    color: #FFFFFF;
    margin: 0 auto 16px auto;
    display: flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 10px 22px rgba(22, 163, 74, 0.25);
}
.pa-complete-title {
    font-size: 1.65rem;
    font-weight: 750;
    color: #111827;
    margin: 0 0 6px 0;
}
.pa-complete-sub {
    font-size: 0.96rem;
    color: #4B5563;
    margin: 0 0 24px 0;
}
.pa-complete-stats {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 12px;
    max-width: 780px;
    margin: 0 auto;
}
.pa-complete-stat {
    background: #FFFFFF;
    border: 1px solid #E5EBE7;
    border-radius: 12px;
    padding: 14px 10px;
}
.pa-complete-stat-label {
    font-size: 0.78rem;
    color: #6B7280;
    margin-bottom: 4px;
}
.pa-complete-stat-val {
    font-size: 1.25rem;
    font-weight: 750;
    color: #111827;
}

/* Primary & Secondary Forest-Green Action Buttons */
.stMain div.stButton > button[kind="primary"],
.stMain div.stFormSubmitButton > button[kind="primary"] {
    background: #134E3A !important;
    color: #FFFFFF !important;
    border: none !important;
    border-radius: 10px !important;
    font-weight: 650 !important;
    min-height: 42px;
    box-shadow: 0 4px 12px rgba(19, 78, 58, 0.18);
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
.stMain div.stButton > button:not([kind="primary"]),
.stMain .st-key-top_right_admin_popover button,
.stMain .st-key-top_notif_popover button {
    background: #FFFFFF !important;
    color: #134E3A !important;
    border: 1px solid #CBD5E1 !important;
    border-radius: 10px !important;
    min-height: 40px;
}
.stMain .st-key-top_right_admin_popover button:hover:not(:disabled),
.stMain .st-key-top_notif_popover button:hover:not(:disabled) {
    background: #E8F5EE !important;
    border-color: #134E3A !important;
}
[data-testid="stPopoverBody"] {
    background-color: #FFFFFF !important;
    color: #111827 !important;
    border: 1px solid #E2E8F0 !important;
    border-radius: 12px !important;
}
[data-testid="stPopoverBody"] p,
[data-testid="stPopoverBody"] span,
[data-testid="stPopoverBody"] strong,
[data-testid="stPopoverBody"] .stCaption {
    color: #111827 !important;
}
[data-testid="stPopoverBody"] code {
    background-color: #E8F5EE !important;
    color: #134E3A !important;
    padding: 2px 6px !important;
    border-radius: 5px !important;
}

/* Legacy helpers kept for compatibility */
.stMain .pf-hero {
    background: linear-gradient(135deg, #134E3A 0%, #166534 100%);
    border-radius: 16px;
    padding: 20px 26px;
    margin-bottom: 16px;
    color: #FFFFFF !important;
}
.pf-section-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
    margin: 14px 0 10px 0;
    padding-bottom: 8px;
    border-bottom: 1px solid #E5EBE7;
}
.pf-section-title { font-size: 1.18rem; font-weight: 700; color: #111827; margin: 0; }
.pf-section-sub { font-size: 0.85rem; color: #4B5563; }

/* Mobile responsiveness */
@media (max-width: 900px) {
    .pa-kpi-grid,
    .pa-complete-stats {
        grid-template-columns: repeat(2, minmax(0, 1fr));
    }
    .pa-welcome-hero {
        flex-direction: column;
        align-items: flex-start;
    }
}
@media (max-width: 600px) {
    .pa-kpi-grid,
    .pa-sources-grid,
    .pa-complete-stats,
    .pa-specs-2col {
        grid-template-columns: 1fr;
    }
}
</style>
"""


def inject_glass_css() -> None:
    st.markdown(LIQUID_GLASS_CSS, unsafe_allow_html=True)


LOGIN_CSS = """
<style>
/* Full white backdrop + centered forest-green/teal login box */
html, body, .stApp,
[data-testid="stAppViewContainer"],
[data-testid="stMain"] {
    background: #F6F9F7 !important;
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
    background: linear-gradient(160deg, #134E3A 0%, #0D3B2C 100%) !important;
    border: 1px solid #0B2E22 !important;
    border-radius: 16px !important;
    padding: 28px 30px 30px 30px !important;
    box-shadow: 0 18px 44px rgba(13, 59, 44, 0.24) !important;
    color: #FFFFFF !important;
}
.pf-login-brand {
    text-align: center;
    font-size: 0.80rem;
    font-weight: 700;
    letter-spacing: 0.10em;
    text-transform: uppercase;
    color: #A7F3D0;
    margin-bottom: 4px;
}
.pf-login-title {
    text-align: center;
    font-size: 2rem;
    font-weight: 700;
    color: #FFFFFF;
    margin: 0 0 18px 0;
}
.pf-login-foot {
    text-align: center;
    font-size: 0.82rem;
    color: #D1FAE5;
    margin-top: 14px;
    line-height: 1.5;
}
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
.st-key-login_show_pw [role="checkbox"] {
    background-color: #FFFFFF !important;
    border: 2px solid #FFFFFF !important;
    border-radius: 4px !important;
}
.st-key-login_show_pw [role="checkbox"][aria-checked="true"] {
    background-color: #16A34A !important;
    border-color: #16A34A !important;
}
.st-key-login_show_pw [role="checkbox"][aria-checked="true"] svg {
    fill: #FFFFFF !important;
    color: #FFFFFF !important;
}
.st-key-login_box div.stButton > button[kind="primary"],
.st-key-login_box div.stFormSubmitButton > button,
.st-key-login_box [data-testid="stFormSubmitButton"] > button,
[data-testid="stVerticalBlockBorderWrapper"] div.stButton > button[kind="primary"],
[data-testid="stVerticalBlockBorderWrapper"] div.stFormSubmitButton > button,
[data-testid="stVerticalBlockBorderWrapper"] [data-testid="stFormSubmitButton"] > button {
    background: #FFFFFF !important;
    color: #134E3A !important;
    border: none !important;
    border-radius: 8px !important;
    min-height: 46px !important;
    font-weight: 700 !important;
    letter-spacing: 0.05em !important;
    box-shadow: 0 6px 18px rgba(0, 0, 0, 0.18) !important;
}
.st-key-login_box div.stButton > button[kind="primary"] p,
.st-key-login_box div.stButton > button[kind="primary"] span,
.st-key-login_box div.stFormSubmitButton > button p,
.st-key-login_box div.stFormSubmitButton > button span,
.st-key-login_box [data-testid="stFormSubmitButton"] > button p,
.st-key-login_box [data-testid="stFormSubmitButton"] > button span,
[data-testid="stVerticalBlockBorderWrapper"] div.stButton > button[kind="primary"] p,
[data-testid="stVerticalBlockBorderWrapper"] div.stButton > button[kind="primary"] span,
[data-testid="stVerticalBlockBorderWrapper"] div.stFormSubmitButton > button p,
[data-testid="stVerticalBlockBorderWrapper"] div.stFormSubmitButton > button span {
    color: #134E3A !important;
}
.st-key-login_box div.stButton > button[kind="primary"]:hover:not(:disabled),
.st-key-login_box div.stFormSubmitButton > button:hover:not(:disabled),
.st-key-login_box [data-testid="stFormSubmitButton"] > button:hover:not(:disabled),
[data-testid="stVerticalBlockBorderWrapper"] div.stButton > button[kind="primary"]:hover:not(:disabled),
[data-testid="stVerticalBlockBorderWrapper"] div.stFormSubmitButton > button:hover:not(:disabled) {
    background: #ECFDF5 !important;
}
</style>
"""


def inject_login_css() -> None:
    st.markdown(LOGIN_CSS, unsafe_allow_html=True)


def render_sidebar_brand() -> None:
    st.markdown(
        """
        <div class="pa-sidebar-brand">
            <div class="pa-brand-icon">
                <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#134E3A" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
                    <path d="M6 2L3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4z"/>
                    <line x1="3" y1="6" x2="21" y2="6"/>
                    <path d="M16 10a4 4 0 0 1-8 0"/>
                </svg>
            </div>
            <div class="pa-brand-text">Prodexa</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_welcome_hero(seller_name: str = '') -> None:
    greeting = f"Welcome back {html.escape(seller_name)}" if seller_name else "Welcome back!"
    st.markdown(
        f"""
        <div class="pa-welcome-hero">
            <div>
                <h1 class="pa-welcome-title">{greeting}</h1>
                <p class="pa-welcome-sub">Automate your product addition process with ease.</p>
            </div>
            <div class="pa-welcome-illus">
                <svg width="230" height="118" viewBox="0 0 230 118" fill="none" xmlns="http://www.w3.org/2000/svg">
                    <ellipse cx="122" cy="64" rx="74" ry="48" fill="#E6F4EC"/>
                    <!-- Leaves -->
                    <path d="M44 98 C30 82, 32 62, 46 56 C52 72, 50 86, 44 98 Z" fill="#86EFAC"/>
                    <path d="M52 98 C56 78, 66 68, 74 72 C68 86, 60 94, 52 98 Z" fill="#34D399"/>
                    <!-- Laptop base & screen -->
                    <rect x="66" y="24" width="112" height="72" rx="8" fill="#134E3A"/>
                    <rect x="72" y="30" width="100" height="60" rx="4" fill="#FFFFFF"/>
                    <path d="M54 96 L190 96 C194 96 196 102 188 104 L56 104 C48 102 50 96 54 96 Z" fill="#94A3B8"/>
                    <!-- Shopping Cart inside screen -->
                    <path d="M92 48 H98 L104 68 H128 L133 53 H100" stroke="#134E3A" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>
                    <circle cx="106" cy="74" r="3" fill="#134E3A"/>
                    <circle cx="125" cy="74" r="3" fill="#134E3A"/>
                    <!-- Green Check Badge -->
                    <circle cx="152" cy="58" r="15" fill="#16A34A"/>
                    <path d="M145 58 L150 63 L159 53" stroke="#FFFFFF" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>
                    <!-- Shipping Box -->
                    <rect x="176" y="68" width="38" height="34" rx="4" fill="#E9C496" stroke="#C89B63" stroke-width="1.5"/>
                    <path d="M190 68 V80 H200 V68" fill="#D4A373"/>
                </svg>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_kpi_row(items: list[dict]) -> None:
    """items: list of dicts with keys label, value, trend (optional), tone ('green'|'blue'|'amber'), icon ('box'|'bolt'|'check'|'clock')."""
    icons = {
        'box': '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.27 6.96 12 12.01 20.73 6.96"/><line x1="12" y1="22.08" x2="12" y2="12"/></svg>',
        'bolt': '<svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>',
        'check': '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><circle cx="12" cy="12" r="10"/><path d="M9 12l2 2 4-4"/></svg>',
        'clock': '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>',
    }
    cards = []
    for item in items:
        tone = item.get('tone', 'green')
        icon_svg = icons.get(item.get('icon', 'box'), icons['box'])
        trend = item.get('trend', '')
        trend_html = f'<span class="pa-kpi-trend">{html.escape(trend)}</span>' if trend else ''
        cards.append(
            f'<div class="pa-kpi-card">'
            f'  <div class="pa-kpi-icon pa-kpi-icon-{tone}">{icon_svg}</div>'
            f'  <div class="pa-kpi-body">'
            f'    <div class="pa-kpi-label">{html.escape(str(item["label"]))}</div>'
            f'    <div class="pa-kpi-val-row">'
            f'      <span class="pa-kpi-value">{html.escape(str(item["value"]))}</span>'
            f'      {trend_html}'
            f'    </div>'
            f'  </div>'
            f'</div>'
        )
    st.markdown(f'<div class="pa-kpi-grid">{"".join(cards)}</div>', unsafe_allow_html=True)


def render_recent_activity(activities: list[tuple[str, str]]) -> None:
    if not activities:
        activities = [('No automation runs yet — start your first upload!', 'Just now')]
    rows = []
    for text, when in activities[:6]:
        rows.append(
            f'<div class="pa-activity-row">'
            f'  <div class="pa-activity-left">'
            f'    <span class="pa-activity-dot">✓</span>'
            f'    <span class="pa-activity-text">{html.escape(text)}</span>'
            f'  </div>'
            f'  <span class="pa-activity-time">{html.escape(when)}</span>'
            f'</div>'
        )
    st.markdown(''.join(rows), unsafe_allow_html=True)


def render_supported_sources() -> None:
    st.markdown(
        """
        <div class="pa-sources-grid">
            <div class="pa-source-tile">
                <div class="pa-source-badge pa-src-pdf">PDF</div>
                <div class="pa-source-label">PDF</div>
            </div>
            <div class="pa-source-tile">
                <div class="pa-source-badge pa-src-img">IMG</div>
                <div class="pa-source-label">Images</div>
            </div>
            <div class="pa-source-tile">
                <div class="pa-source-badge pa-src-api">API</div>
                <div class="pa-source-label">Seller API</div>
            </div>
            <div class="pa-source-tile">
                <div class="pa-source-badge pa-src-csv">CSV</div>
                <div class="pa-source-label">CSV</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_wizard_stepper(active_step: int, completed_steps: set[int] | None = None) -> None:
    completed = completed_steps or set()
    labels = [
        (1, 'Upload Source'),
        (2, 'Review Data'),
        (3, 'Configure & Run'),
        (4, 'View Results'),
    ]
    nodes = []
    for num, label in labels:
        if num in completed and num != active_step:
            cls = 'pa-wizard-step is-done'
            badge = '✓'
        elif num == active_step:
            cls = 'pa-wizard-step is-active'
            badge = str(num)
        else:
            cls = 'pa-wizard-step'
            badge = str(num)
        nodes.append(
            f'<div class="{cls}">'
            f'  <div class="pa-wizard-circle">{badge}</div>'
            f'  <div class="pa-wizard-label">{html.escape(label)}</div>'
            f'</div>'
        )
    st.markdown(
        f'<div class="pa-wizard-stepper"><div class="pa-wizard-line"></div>{"".join(nodes)}</div>',
        unsafe_allow_html=True,
    )


def render_alt_sources_card() -> None:
    st.markdown(
        """
        <div class="pa-alt-title">You can also use:</div>
        <div class="pa-alt-item">
            <div class="pa-alt-icon">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 10h-1.26A8 8 0 1 0 9 20h9a5 5 0 0 0 0-10z"/></svg>
            </div>
            <div>
                <div class="pa-alt-name">Seller API / Direct URL</div>
                <div class="pa-alt-desc">Fetch catalogue files or product data from a direct URL.</div>
            </div>
        </div>
        <div class="pa-alt-item">
            <div class="pa-alt-icon">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/></svg>
            </div>
            <div>
                <div class="pa-alt-name">Image Extraction</div>
                <div class="pa-alt-desc">Extract details directly from product photos or scans.</div>
            </div>
        </div>
        <div class="pa-alt-item">
            <div class="pa-alt-icon">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="8" y1="13" x2="16" y2="13"/><line x1="8" y1="17" x2="16" y2="17"/></svg>
            </div>
            <div>
                <div class="pa-alt-name">Bulk CSV / Excel Upload</div>
                <div class="pa-alt-desc">Upload pre-prepared CSV, Excel, Word, or PowerPoint files.</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_product_features_badge(features: list[str]) -> None:
    if not features:
        items_html = '<div class="pa-feature-row">• No special features extracted yet</div>'
    else:
        items_html = ''.join(
            f'<div class="pa-feature-row">'
            f'<span style="color:#16A34A;font-weight:700;">✓</span> '
            f'<span>{html.escape(str(f))}</span>'
            f'</div>'
            for f in features[:6]
        )
    st.markdown(
        f'<div class="pa-features-box">'
        f'  <div class="pa-features-pill">Special Features</div>'
        f'  {items_html}'
        f'</div>',
        unsafe_allow_html=True,
    )


def render_product_details_table(product: dict, category_label: str = '', brand_label: str = '') -> None:
    price_val = product.get('price')
    price_str = f'₹ {price_val:,.2f}' if isinstance(price_val, (int, float)) and price_val > 0 else 'Not set'
    core_rows = [
        ('Title', product.get('title') or '—'),
        ('Category', category_label or '—'),
        ('Brand', brand_label or product.get('brand') or '—'),
        ('SKU', product.get('sku') or '—'),
        ('Price', price_str),
        ('Unit', product.get('unit') or 'PIECE'),
        ('MOQ', str(product.get('moq') or 1)),
        ('Stock', str(product.get('stock') or 100)),
    ]
    core_html = ''.join(
        f'<div class="pa-detail-k">{html.escape(k)}:</div>'
        f'<div class="pa-detail-v">{html.escape(str(v))}</div>'
        for k, v in core_rows
    )
    specs = product.get('specs') or {}
    spec_items = [(str(k), str(v)) for k, v in specs.items() if str(v).strip()]
    specs_html = ''.join(
        f'<div class="pa-spec-pair">'
        f'<span class="pa-detail-k">{html.escape(k)}:</span>'
        f'<span class="pa-detail-v">{html.escape(v)}</span>'
        f'</div>'
        for k, v in spec_items[:10]
    )
    specs_block = f'<div class="pa-specs-2col">{specs_html}</div>' if specs_html else ''
    st.markdown(
        f'<div class="pa-detail-grid">{core_html}</div>{specs_block}',
        unsafe_allow_html=True,
    )


def render_completion_card(
    products_added: int,
    time_taken: str,
    success_rate: str,
    run_at: str,
    title: str = 'Automation Completed Successfully!',
    subtitle: str = 'Your products have been added to the catalog.',
) -> None:
    st.markdown(
        f"""
        <div class="pa-complete-wrap">
            <div class="pa-complete-check">
                <svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
                    <polyline points="20 6 9 17 4 12"/>
                </svg>
            </div>
            <h2 class="pa-complete-title">{html.escape(title)}</h2>
            <p class="pa-complete-sub">{html.escape(subtitle)}</p>
            <div class="pa-complete-stats">
                <div class="pa-complete-stat">
                    <div class="pa-complete-stat-label">Products Added</div>
                    <div class="pa-complete-stat-val">{html.escape(str(products_added))}</div>
                </div>
                <div class="pa-complete-stat">
                    <div class="pa-complete-stat-label">Time Taken</div>
                    <div class="pa-complete-stat-val">{html.escape(str(time_taken))}</div>
                </div>
                <div class="pa-complete-stat">
                    <div class="pa-complete-stat-label">Success Rate</div>
                    <div class="pa-complete-stat-val">{html.escape(str(success_rate))}</div>
                </div>
                <div class="pa-complete-stat">
                    <div class="pa-complete-stat-label">Run At</div>
                    <div class="pa-complete-stat-val">{html.escape(str(run_at))}</div>
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


# Legacy helper wrappers
def render_hero(seller_email: str) -> None:
    raw_name = (seller_email or '').split('@')[0].strip() or seller_email or 'Seller'
    render_welcome_hero(raw_name)


def render_stat_cards(stats: list[tuple[str, str]]) -> None:
    tones = ['green', 'blue', 'green', 'amber']
    icons = ['box', 'bolt', 'check', 'clock']
    items = [
        {'label': label, 'value': val, 'tone': tones[i % 4], 'icon': icons[i % 4]}
        for i, (label, val) in enumerate(stats)
    ]
    render_kpi_row(items)


def render_section_header(title: str, subtitle: str = '') -> None:
    sub_html = f'<span class="pf-section-sub">{html.escape(subtitle)}</span>' if subtitle else ''
    st.markdown(
        f'<div class="pf-section-head">'
        f'<div class="pf-section-title">{html.escape(title)}</div>'
        f'{sub_html}'
        f'</div>',
        unsafe_allow_html=True,
    )


def render_stepper(steps: list[tuple[str, str]]) -> None:
    done = {i for i, (_, s) in enumerate(steps, 1) if s == 'done'}
    active = next((i for i, (_, s) in enumerate(steps, 1) if s == 'active'), 1)
    render_wizard_stepper(min(active, 4), done)
