import streamlit as st

PAGES = {
    "Dashboard": "dashboard",
    "AI Finance Assistant": "ai_finance",
    "Transactions": "transactions",
    "Budgets": "budgets",
    "Savings Goals": "savings",
    "Insights": "insights",
    "Settings": "settings",
}


def render_sidebar():
    with st.sidebar:
        st.markdown("## SpendWise AI")
        st.markdown("---")
        # Keyed so other pages can switch pages via a callback (single nav mechanism).
        selected_label = st.selectbox("Navigation", list(PAGES.keys()), key="nav_select")
    return PAGES[selected_label]
