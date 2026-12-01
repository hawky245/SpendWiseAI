"""Savings Goals page for SpendWise AI (Phase 6).

Clean, uncluttered layout with dark navy/teal theme matching the app.
"""

import datetime

import plotly.graph_objects as go
import streamlit as st

from database import profiles
from modules import savings_manager as sm


def inr(value):
    return f"₹{value:,.2f}"


def _context():
    """(profile_id, opening_balance, name) from completed onboarding."""
    summary = profiles.get_active_profile_summary()
    if not summary or not summary.get("preference"):
        return None, None, None
    return summary["id"], summary["preference"].get("current_balance") or 0.0, summary["name"]


def _goal_card(goal: dict, profile_id: int):
    """Render a single savings goal card with progress."""
    percentage = goal["percentage"]
    status = goal["status"]
    target_date = goal.get("target_date")
    deadline_status = goal.get("deadline_status")

    # Card border color based on status and deadline
    if status == "completed":
        border_color = "#10B981"
        status_badge = "✅ Completed"
    elif deadline_status == "overdue":
        border_color = "#EF4444"
        status_badge = "⏰ Overdue"
    elif deadline_status == "approaching":
        border_color = "#F59E0B"
        status_badge = "🔥 Due this week"
    elif deadline_status == "soon":
        border_color = "#F59E0B"
        status_badge = "📅 Due soon"
    else:
        border_color = "#14B8A6"
        status_badge = "🎯 Active"

    with st.container(border=True):
        st.markdown(
            f"""
            <div style="border-left: 4px solid {border_color}; padding-left: 1rem;">
            """,
            unsafe_allow_html=True,
        )

        cols = st.columns([3, 1])
        with cols[0]:
            st.markdown(f"**{goal['name']}**")
            if target_date:
                st.caption(f"Target date: {target_date}")
        with cols[1]:
            st.badge(status_badge)

        # Progress bar
        progress_val = min(percentage / 100, 1.0)
        st.progress(
            progress_val,
            text=f"Progress: {percentage:.1f}% · {inr(goal['saved'])} / {inr(goal['target'])} · Remaining: {inr(goal['remaining'])}"
        )

        # Show contribution count
        if goal.get("contribution_count", 0) > 0:
            st.caption(f"{goal['contribution_count']} contribution(s) · "
                       f"Latest: {goal['contributions'][0]['date'] if goal.get('contributions') else '—'}")

        st.markdown("</div>", unsafe_allow_html=True)

        # Action buttons
        btn_cols = st.columns([1, 1, 1, 5])
        if btn_cols[0].button("Contribute", key=f"goal_contrib_{goal['goal_id']}", width="stretch"):
            st.session_state.goal_contrib_id = goal['goal_id']
            st.rerun()
        if btn_cols[1].button("Edit", key=f"goal_edit_{goal['goal_id']}", width="stretch"):
            st.session_state.goal_edit_id = goal['goal_id']
            st.rerun()
        if btn_cols[2].button("Delete", key=f"goal_del_{goal['goal_id']}", width="stretch"):
            st.session_state.goal_delete_pending = goal['goal_id']
            st.rerun()


def _create_goal_form(profile_id: int):
    """Render the create goal form."""
    with st.form("create_goal_form"):
        st.subheader(":material/add_circle: Create New Savings Goal")

        col1, col2 = st.columns(2)
        name = col1.text_input("Goal Name", placeholder="e.g. New Laptop")
        target_amount = col2.number_input("Target Amount (₹)", min_value=1.0, step=1000.0, format="%.2f")

        col3, col4 = st.columns(2)
        target_date = col3.date_input("Target Date (optional)", value=None, format="YYYY-MM-DD")
        current_saved = col4.number_input("Already Saved (₹)", min_value=0.0, step=100.0, format="%.2f", value=0.0)

        description = st.text_area("Description (optional)", height=68)

        submitted = st.form_submit_button("Create Goal", type="primary")
        if submitted:
            if not target_amount or target_amount <= 0:
                st.error("Target amount must be positive.")
                return
            target_date_str = target_date.isoformat() if target_date else None
            goal_id, error = sm.create_goal(profile_id, name, target_amount, target_date_str, description)
            if error:
                st.error(error)
            else:
                # If user specified already-saved amount, add it as initial contribution
                if current_saved > 0:
                    contrib_id, error = sm.add_contribution(goal_id, profile_id, current_saved)
                    if error:
                        st.warning(f"Goal created but initial contribution failed: {error}")
                    else:
                        st.success("Goal created with initial contribution!")
                else:
                    st.success("Goal created successfully!")
                st.rerun()


def _edit_goal_form(profile_id: int, goal_id: int):
    """Render the edit goal form."""
    goal = sm.get_goal(goal_id, profile_id)
    if not goal:
        st.error("Goal not found.")
        st.session_state.pop("goal_edit_id", None)
        st.rerun()
        return

    with st.form("edit_goal_form"):
        st.subheader(f":material/edit: Edit Goal: {goal['name']}")

        col1, col2 = st.columns(2)
        name = col1.text_input("Goal Name", value=goal['name'])
        target_amount = col2.number_input("Target Amount (₹)", value=float(goal['target_amount']), min_value=1.0, step=1000.0, format="%.2f")

        col3, col4 = st.columns(2)
        target_date_val = None
        if goal.get('target_date'):
            try:
                target_date_val = datetime.date.fromisoformat(goal['target_date'])
            except Exception:
                pass
        target_date = col3.date_input("Target Date (optional)", value=target_date_val, format="YYYY-MM-DD")
        status = col4.selectbox("Status", ["active", "completed"], index=0 if goal['status'] == 'active' else 1)

        description = st.text_area("Description (optional)", value=goal.get("description") or "", height=68)

        col_save, col_cancel = st.columns(2)
        saved = col_save.form_submit_button("Save Changes", type="primary")
        cancelled = col_cancel.form_submit_button("Cancel")

        if cancelled:
            st.session_state.pop("goal_edit_id", None)
            st.rerun()
        if saved:
            target_date_str = target_date.isoformat() if target_date else None
            ok, error = sm.update_goal(goal_id, profile_id, name, target_amount, target_date_str, description, status)
            if error:
                st.error(error)
            else:
                st.success("Goal updated!")
                st.session_state.pop("goal_edit_id", None)
                st.rerun()


def _delete_confirmation(profile_id: int, goal_id: int):
    """Show delete confirmation."""
    goal = sm.get_goal(goal_id, profile_id)
    if not goal:
        st.session_state.pop("goal_delete_pending", None)
        st.rerun()
        return

    st.warning(f"Delete goal **{goal['name']}** and all its contributions? This cannot be undone.")
    col1, col2 = st.columns(2)
    if col1.button("Yes, delete", key=f"goal_del_yes_{goal_id}", type="primary"):
        ok, error = sm.delete_goal(goal_id, profile_id)
        st.session_state.pop("goal_delete_pending", None)
        if ok:
            st.success("Goal deleted.")
        else:
            st.error(error or "Failed to delete goal.")
        st.rerun()
    if col2.button("Cancel", key=f"goal_del_no_{goal_id}"):
        st.session_state.pop("goal_delete_pending", None)
        st.rerun()


def _contribution_form(profile_id: int, goal_id: int):
    """Render the add contribution form."""
    goal = sm.get_goal(goal_id, profile_id)
    if not goal:
        st.error("Goal not found.")
        st.session_state.pop("goal_contrib_id", None)
        st.rerun()
        return

    if goal["status"] == "completed":
        st.info("This goal is already completed. You cannot add more contributions unless you reopen it.")
        if st.button("Close", key="close_contrib_form"):
            st.session_state.pop("goal_contrib_id", None)
            st.rerun()
        return

    remaining = goal["target_amount"] - goal["current_saved"]

    with st.form("contribution_form"):
        st.subheader(f":material/savings: Add Contribution to **{goal['name']}**")
        st.caption(f"Target: {inr(goal['target_amount'])} · Saved: {inr(goal['current_saved'])} · Remaining: {inr(remaining)}")

        col1, col2 = st.columns(2)
        amount = col1.number_input("Amount (₹)", min_value=1.0, max_value=remaining, step=100.0, format="%.2f")
        date = col2.date_input("Date", value=datetime.date.today(), format="YYYY-MM-DD")

        submitted = st.form_submit_button("Add Contribution", type="primary")
        if submitted:
            if amount <= 0:
                st.error("Amount must be positive.")
                return
            date_str = date.isoformat()
            contrib_id, error = sm.add_contribution(goal_id, profile_id, amount, date_str)
            if error:
                st.error(error)
            else:
                st.success(f"Contribution of {inr(amount)} added!")
                st.session_state.pop("goal_contrib_id", None)
                st.rerun()
        if st.form_submit_button("Cancel"):
            st.session_state.pop("goal_contrib_id", None)
            st.rerun()


def _contribution_history(goal_id: int, profile_id: int):
    """Show contribution history for a goal."""
    goal = sm.get_goal(goal_id, profile_id)
    if not goal or not goal.get("contributions"):
        return

    st.markdown("**Contribution History**")
    for contrib in goal["contributions"]:
        with st.container(border=True):
            cols = st.columns([3, 1, 1])
            cols[0].markdown(f"**{inr(contrib['amount'])}** on {contrib['date']}")
            if cols[1].button("Remove", key=f"contrib_del_{contrib['id']}", width="stretch"):
                st.session_state.contrib_delete_pending = contrib['id']
                st.rerun()


def _contrib_delete_confirmation(profile_id: int, contrib_id: int):
    """Show delete confirmation for a contribution."""
    st.warning("Remove this contribution? This will reduce your saved amount.")
    col1, col2 = st.columns(2)
    if col1.button("Yes, remove", key=f"contrib_del_yes_{contrib_id}", type="primary"):
        ok, error = sm.remove_contribution(contrib_id, profile_id)
        st.session_state.pop("contrib_delete_pending", None)
        if ok:
            st.success("Contribution removed.")
        else:
            st.error(error or "Failed to remove contribution.")
        st.rerun()
    if col2.button("Cancel", key=f"contrib_del_no_{contrib_id}"):
        st.session_state.pop("contrib_delete_pending", None)
        st.rerun()


def _overall_progress_chart(summary: dict):
    """Create a chart showing overall savings progress."""
    if summary["count"] == 0:
        return None

    goals = summary["goals"]
    names = [g["name"] for g in goals]
    targets = [g["target"] for g in goals]
    saved = [g["saved"] for g in goals]
    percentages = [g["percentage"] for g in goals]

    fig = go.Figure()

    # Target bars (background)
    fig.add_trace(go.Bar(
        name="Target",
        y=names,
        x=targets,
        orientation="h",
        marker_color="rgba(20, 184, 166, 0.3)",
        hovertemplate="%{y}<br>Target: ₹%{x:,.2f}<extra></extra>",
    ))

    # Saved bars (foreground)
    fig.add_trace(go.Bar(
        name="Saved",
        y=names,
        x=saved,
        orientation="h",
        marker_color="#14B8A6",
        text=[f"{p:.1f}%" for p in percentages],
        textposition="outside",
        textfont=dict(color="#FFFFFF", size=11),
        hovertemplate="%{y}<br>Saved: ₹%{x:,.2f} (%{text})<extra></extra>",
    ))

    fig.update_layout(
        barmode="overlay",
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#FFFFFF"),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(l=120, r=20, t=20, b=40),
        height=max(200, len(names) * 40 + 50),
        xaxis=dict(gridcolor="#1E293B", title="Amount (₹)"),
        yaxis=dict(title="", autorange="reversed"),
    )
    return fig


def render_savings():
    st.title(":material/savings: Savings Goals")

    profile_id, opening, name = _context()
    if profile_id is None:
        st.info(
            "Complete the quick onboarding on the Dashboard first — savings goals need your financial profile.",
            icon=":material/person_add:",
        )
        return

    # Get summary for dashboard
    summary = sm.get_active_goals_summary(profile_id)
    all_goals = sm.get_all_goals_progress(profile_id)

    # Handle edit form
    if st.session_state.get("goal_edit_id"):
        _edit_goal_form(profile_id, st.session_state.goal_edit_id)
        st.markdown("---")

    # Handle delete confirmation
    if st.session_state.get("goal_delete_pending"):
        _delete_confirmation(profile_id, st.session_state.goal_delete_pending)
        st.markdown("---")

    # Handle contribution form
    if st.session_state.get("goal_contrib_id"):
        _contribution_form(profile_id, st.session_state.goal_contrib_id)
        st.markdown("---")

    # Handle contribution deletion
    if st.session_state.get("contrib_delete_pending"):
        _contrib_delete_confirmation(profile_id, st.session_state.contrib_delete_pending)
        st.markdown("---")

    # Summary metrics
    if summary["count"] > 0:
        st.subheader(":material/analytics: Savings Overview")
        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Active Goals", summary["count"])
        col2.metric("Total Target", inr(summary["total_target"]))
        col3.metric("Total Saved", inr(summary["total_saved"]))
        remaining = summary["total_target"] - summary["total_saved"]
        col4.metric("Remaining", inr(remaining))

        # Overall progress chart
        fig = _overall_progress_chart(summary)
        if fig:
            st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})

        st.markdown("---")

    # Active goals
    active_goals = [g for g in all_goals if g["status"] == "active"]
    if active_goals:
        st.subheader(":material/flag: Active Goals")
        for goal in active_goals:
            _goal_card(goal, profile_id)
            _contribution_history(goal["goal_id"], profile_id)
    else:
        st.info("No active savings goals yet. Create your first goal below!")

    st.markdown("---")

    # Completed goals
    completed_goals = [g for g in all_goals if g["status"] == "completed"]
    if completed_goals:
        st.subheader(":material/check_circle: Completed Goals")
        for goal in completed_goals:
            with st.container(border=True):
                st.markdown(f"**✅ {goal['name']}** — Target: {inr(goal['target'])} · Saved: {inr(goal['saved'])}")
                if goal.get("target_date"):
                    st.caption(f"Target date: {goal['target_date']}")
                if st.button("Reopen", key=f"goal_reopen_{goal['goal_id']}", width="stretch"):
                    ok, error = sm.update_goal(goal["goal_id"], profile_id, goal["name"], goal["target"],
                                               goal.get("target_date"), goal.get("description"), "active")
                    if ok:
                        st.success("Goal reopened!")
                        st.rerun()
                    else:
                        st.error(error)

    st.markdown("---")
    _create_goal_form(profile_id)