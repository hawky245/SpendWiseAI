"""Budgets page for SpendWise AI (Phase 6).

Clean, uncluttered layout with dark navy/teal theme matching the app.
"""

import datetime

import plotly.graph_objects as go
import streamlit as st

from database import profiles
from modules import budget_manager as bm
from modules import transaction_manager as tm


def inr(value):
    return f"₹{value:,.2f}"


def _context():
    """(profile_id, opening_balance, name) from completed onboarding."""
    summary = profiles.get_active_profile_summary()
    if not summary or not summary.get("preference"):
        return None, None, None
    return summary["id"], summary["preference"].get("current_balance") or 0.0, summary["name"]


def _month_selector(months: list, default_idx: int = 0) -> str:
    """Render a month selector and return selected month key (YYYY-MM)."""
    if not months:
        return ""
    labels = [f"{m[:4]}-{m[5:]}" for m in months]
    selected = st.selectbox(
        "Select month",
        range(len(months)),
        format_func=lambda i: labels[i],
        index=min(default_idx, len(months) - 1),
        key="budgets_month_select",
    )
    return months[selected]


def _select_current_month(months: list, current_key: str):
    """Callback for the This Month button."""
    if current_key in months:
        st.session_state.budgets_month_select = months.index(current_key)


def _budget_overview_chart(overview: dict):
    """Create a horizontal bar chart showing budget vs spending per category."""
    budgets = overview.get("budgets", [])
    if not budgets:
        return None

    categories = [b["category"] for b in budgets]
    spent = [b["spent"] for b in budgets]
    remaining = [b["remaining"] for b in budgets]

    fig = go.Figure()

    # Spent bars
    fig.add_trace(go.Bar(
        name="Spent",
        y=categories,
        x=spent,
        orientation="h",
        marker_color="#F87171",
        text=[inr(s) for s in spent],
        textposition="outside",
        textfont=dict(color="#FFFFFF", size=11),
        hovertemplate="%{y}<br>Spent: ₹%{x:,.2f}<extra></extra>",
    ))

    # Remaining bars (stacked on top)
    fig.add_trace(go.Bar(
        name="Remaining",
        y=categories,
        x=remaining,
        orientation="h",
        marker_color="#34D399",
        text=[inr(r) for r in remaining],
        textposition="outside",
        textfont=dict(color="#FFFFFF", size=11),
        hovertemplate="%{y}<br>Remaining: ₹%{x:,.2f}<extra></extra>",
    ))

    fig.update_layout(
        barmode="stack",
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#FFFFFF"),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(l=120, r=20, t=20, b=40),
        height=max(200, len(categories) * 40 + 50),
        xaxis=dict(gridcolor="#1E293B", title="Amount (₹)"),
        yaxis=dict(title="", autorange="reversed"),
    )
    return fig


def _budget_progress_chart(overview: dict):
    """Create a gauge/progress chart for overall budget utilization."""
    total_budget = overview.get("total_budget", 0)
    percentage = overview.get("total_percentage", 0)

    if total_budget == 0:
        return None

    fig = go.Figure(go.Indicator(
        mode="gauge+number",
        value=percentage,
        number={'suffix': "%", 'font': {'size': 40, 'color': '#FFFFFF'}},
        title={'text': "Total Budget Utilization", 'font': {'size': 16, 'color': '#94A3B8'}},
        gauge={
            'axis': {'range': [None, 100], 'tickcolor': '#94A3B8', 'tickfont': {'color': '#94A3B8'}},
            'bar': {'color': "#14B8A6"},
            'bgcolor': "rgba(0,0,0,0)",
            'borderwidth': 0,
            'steps': [
                {'range': [0, 75], 'color': 'rgba(52, 211, 153, 0.2)'},
                {'range': [75, 90], 'color': 'rgba(245, 158, 11, 0.3)'},
                {'range': [90, 100], 'color': 'rgba(248, 113, 113, 0.3)'},
                {'range': [100, 150], 'color': 'rgba(248, 113, 113, 0.5)'},
            ],
            'threshold': {
                'line': {'color': "#F87171", 'width': 4},
                'thickness': 0.75,
                'value': 100
            }
        }
    ))

    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#FFFFFF"),
        margin=dict(l=20, r=20, t=40, b=20),
        height=250,
    )
    return fig


def _alert_badge(alert: str):
    """Render an alert badge based on alert level."""
    if alert == "exceeded":
        return st.badge("🔴 Exceeded", color="red")
    elif alert == "critical":
        return st.badge("🟠 Critical (90%+)", color="orange")
    elif alert == "warning":
        return st.badge("🟡 Warning (75%+)", color="yellow")
    return None


def _budget_card(budget: dict, profile_id: int, opening: float):
    """Render a single budget card with progress bar."""
    alert = budget["alert"]
    percentage = budget["percentage"]

    # Card border color based on alert
    border_colors = {
        "exceeded": "#EF4444",
        "critical": "#F59E0B",
        "warning": "#F59E0B",
        None: "#1E293B",
    }
    border_color = border_colors.get(alert, "#1E293B")

    with st.container(border=True):
        st.markdown(
            f"""
            <div style="border-left: 4px solid {border_color}; padding-left: 1rem;">
            """,
            unsafe_allow_html=True,
        )

        cols = st.columns([3, 1, 1])
        with cols[0]:
            st.markdown(f"**{budget['name']}**")
            st.caption(f"Category: {budget['category']} · Month: {budget['month_key'][:4]}-{budget['month_key'][5:]}")
        with cols[1]:
            st.metric("Limit", inr(budget['limit']))
        with cols[2]:
            st.metric("Spent", inr(budget['spent']))

        # Progress bar
        progress_val = min(percentage / 100, 1.0)
        st.progress(progress_val, text=f"Used: {percentage:.1f}% · Remaining: {inr(budget['remaining'])}")

        # Alert badge
        if alert:
            _alert_badge(alert)

        st.markdown("</div>", unsafe_allow_html=True)

        # Action buttons
        btn_cols = st.columns([1, 1, 6])
        if btn_cols[0].button("Edit", key=f"budget_edit_{budget['budget_id']}", width="stretch"):
            st.session_state.budget_edit_id = budget['budget_id']
            st.rerun()
        if btn_cols[1].button("Delete", key=f"budget_del_{budget['budget_id']}", width="stretch"):
            st.session_state.budget_delete_pending = budget['budget_id']
            st.rerun()


def _create_budget_form(profile_id: int):
    """Render the create budget form."""
    with st.form("create_budget_form"):
        st.subheader(":material/add_circle: Create New Budget")

        col1, col2 = st.columns(2)
        name = col1.text_input("Budget Name", placeholder="e.g. Food Budget")
        category = col2.selectbox("Category", tm.EXPENSE_CATEGORIES)

        col3, col4 = st.columns(2)
        limit_amount = col3.number_input("Monthly Limit (₹)", min_value=1.0, step=100.0, format="%.2f")
        current_month = datetime.date.today().strftime("%Y-%m")
        start_month = col4.text_input("Start Month (YYYY-MM)", value=current_month, max_chars=7)

        description = st.text_area("Description (optional)", height=68)

        submitted = st.form_submit_button("Create Budget", type="primary")
        if submitted:
            if not limit_amount or limit_amount <= 0:
                st.error("Budget limit must be positive.")
                return
            budget_id, error = bm.create_budget(profile_id, name, category, limit_amount, start_month, description)
            if error:
                st.error(error)
            else:
                st.success("Budget created successfully!")
                st.rerun()


def _edit_budget_form(profile_id: int, budget_id: int):
    """Render the edit budget form."""
    budget = bm.get_budget(budget_id, profile_id)
    if not budget:
        st.error("Budget not found.")
        st.session_state.pop("budget_edit_id", None)
        st.rerun()
        return

    with st.form("edit_budget_form"):
        st.subheader(f":material/edit: Edit Budget: {budget['name']}")

        col1, col2 = st.columns(2)
        name = col1.text_input("Budget Name", value=budget['name'])
        category = col2.selectbox(
            "Category",
            tm.EXPENSE_CATEGORIES,
            index=tm.EXPENSE_CATEGORIES.index(budget['category']),
        )

        col3, col4 = st.columns(2)
        limit_amount = col3.number_input("Monthly Limit (₹)", value=float(budget['limit_amount']), min_value=1.0, step=100.0, format="%.2f")
        start_month = col4.text_input("Start Month (YYYY-MM)", value=budget['start_month'], max_chars=7)

        description = st.text_area("Description (optional)", value=budget.get("description") or "", height=68)

        col_save, col_cancel = st.columns(2)
        saved = col_save.form_submit_button("Save Changes", type="primary")
        cancelled = col_cancel.form_submit_button("Cancel")

        if cancelled:
            st.session_state.pop("budget_edit_id", None)
            st.rerun()
        if saved:
            ok, error = bm.update_budget(budget_id, profile_id, name, category, limit_amount, start_month, description)
            if error:
                st.error(error)
            else:
                st.success("Budget updated!")
                st.session_state.pop("budget_edit_id", None)
                st.rerun()


def _delete_confirmation(profile_id: int, budget_id: int):
    """Show delete confirmation."""
    budget = bm.get_budget(budget_id, profile_id)
    if not budget:
        st.session_state.pop("budget_delete_pending", None)
        st.rerun()
        return

    st.warning(f"Delete budget **{budget['name']}**? This cannot be undone.")
    col1, col2 = st.columns(2)
    if col1.button("Yes, delete", key=f"budget_del_yes_{budget_id}", type="primary"):
        ok, error = bm.delete_budget(budget_id, profile_id)
        st.session_state.pop("budget_delete_pending", None)
        if ok:
            st.success("Budget deleted.")
        else:
            st.error(error or "Failed to delete budget.")
        st.rerun()
    if col2.button("Cancel", key=f"budget_del_no_{budget_id}"):
        st.session_state.pop("budget_delete_pending", None)
        st.rerun()


def render_budgets():
    st.title(":material/account_balance_wallet: Budgets")

    profile_id, opening, name = _context()
    if profile_id is None:
        st.info(
            "Complete the quick onboarding on the Dashboard first — budgets need your financial profile.",
            icon=":material/person_add:",
        )
        return

    # Get available months (both with budgets and with transactions)
    budget_months = bm.get_available_budget_months(profile_id)
    txn_months = bm.get_available_months(profile_id) if hasattr(bm, 'get_available_months') else []

    # Import from insights for month utilities
    from modules import insights as ins
    txn_months = ins.get_available_months(profile_id)

    all_months = sorted(set(budget_months + txn_months), reverse=True)
    current_key = datetime.date.today().strftime("%Y-%m")

    # Ensure current month is available for selection
    selector_months = list(all_months)
    if current_key not in selector_months:
        selector_months.insert(0, current_key)

    # Month selector
    col1, col2 = st.columns([3, 1])
    with col1:
        selected_month = _month_selector(selector_months)
    with col2:
        st.button(
            ":material.today: This Month",
            width="stretch",
            on_click=_select_current_month,
            args=(selector_months, current_key),
        )

    if not selected_month:
        st.info("No data available. Add transactions or create a budget to get started.")
        return

    # Get budget overview
    overview = bm.get_budget_overview(profile_id, selected_month)

    # Handle edit form
    if st.session_state.get("budget_edit_id"):
        _edit_budget_form(profile_id, st.session_state.budget_edit_id)
        st.markdown("---")

    # Handle delete confirmation
    if st.session_state.get("budget_delete_pending"):
        _delete_confirmation(profile_id, st.session_state.budget_delete_pending)
        st.markdown("---")

    # Overview metrics
    st.subheader(f":material/analytics: Budget Overview — {selected_month[:4]}-{selected_month[5:]}")

    if overview["budget_count"] == 0:
        st.info("No budgets set for this month. Create your first budget below.")
    else:
        # Summary metrics
        mcol1, mcol2, mcol3, mcol4 = st.columns(4)
        mcol1.metric("Total Budget", inr(overview["total_budget"]))
        mcol2.metric("Total Spent", inr(overview["total_spent"]))
        mcol3.metric("Remaining", inr(overview["total_remaining"]))
        mcol4.metric("Utilization", f"{overview['total_percentage']:.1f}%")

        # Alerts summary
        if overview["exceeded_count"] > 0:
            st.error(f"🔴 {overview['exceeded_count']} budget(s) exceeded!")
        if overview["critical_count"] > 0:
            st.warning(f"🟠 {overview['critical_count']} budget(s) at 90%+")
        if overview["warning_count"] > 0:
            st.warning(f"🟡 {overview['warning_count']} budget(s) at 75%+")

        st.markdown("---")

        # Charts
        col1, col2 = st.columns([2, 1])
        with col1:
            fig = _budget_overview_chart(overview)
            if fig:
                st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
        with col2:
            fig = _budget_progress_chart(overview)
            if fig:
                st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})

        st.markdown("---")

        # Budget cards
        st.subheader(":material/list_alt: Category Budgets")
        for budget in overview["budgets"]:
            _budget_card(budget, profile_id, opening)

    st.markdown("---")
    _create_budget_form(profile_id)


# Helper needed by budget_manager
def get_available_months(profile_id: int) -> list:
    """Get list of months (YYYY-MM) that have transactions, sorted newest first."""
    from modules import insights as ins
    return ins.get_available_months(profile_id)


# Attach to module for budget_manager
bm.get_available_months = get_available_months