import json

import streamlit as st

from config import Config
from database.db import init_db
from database import profiles
from modules import balance_calculator as calc
from modules import insights, transaction_manager as tm
from modules.transaction_manager import TypeLabels
from ui.ai_assistant import render_ai_assistant
from ui.budgets import render_budgets
from ui.insights import render_insights, render_dashboard_insights
from ui.onboarding import render_onboarding
from ui.savings import render_savings
from ui.settings import render_settings
from ui.styles import apply_theme
from ui.sidebar import render_sidebar
from ui.transactions import inr, render_transactions
from modules import budget_manager as bm
from modules import savings_manager as sm


def _render_dashboard():
    # Read the profile fresh every run: a cached status/summary can outlive the
    # database row it points at, and later writes would then fail on the FK.
    status = profiles.get_onboarding_status()

    reset = st.session_state.pop("demo_reset_done", None)
    if reset:
        st.success(
            "Demo user reset complete — the app is back to a fresh state. "
            f"Deleted {sum(reset['deleted'].values())} record(s); backup saved to "
            f"`{reset['backup']}`.",
            icon=":material/check_circle:",
        )

    if not status or status["status"] != "completed":
        render_onboarding()
        return

    summary = profiles.get_active_profile_summary()

    name = summary["name"] if summary else "there"
    st.title(f"👋 Welcome back, {name}!")
    st.markdown(
        '<p style="color:#94A3B8;font-size:1.1rem;">'
        + Config.APP_TAGLINE
        + "</p>",
        unsafe_allow_html=True,
    )
    st.markdown("---")

    if summary and summary.get("preference"):
        pref = summary["preference"]
        opening = pref.get("current_balance") or 0.0
        breakdown = calc.balance_breakdown(summary["id"], opening)
        m_start, m_end = calc.current_month_range()
        month = calc.month_summary(summary["id"], m_start, m_end)

        cols = st.columns(4)
        cols[0].metric("Current balance", inr(breakdown["balance"]))
        cols[1].metric("Income this month", inr(month["income"]))
        cols[2].metric("Expenses this month", inr(month["expenses"]))
        cols[3].metric("Transactions this month", month["count"])
        if breakdown["balance"] < 0:
            st.warning("Your balance is negative — you've spent beyond what you actually have.")

        st.markdown("---")
        recent = tm.list_for_profile(summary["id"], order="newest")[:5]
        st.markdown("#### Recent transactions")
        if not recent and breakdown["transaction_count"] == 0:
            st.info(
                "No transactions yet. Open the Transactions page to record money you've "
                "actually received or spent — your onboarding income sources are kept as "
                "expectations only and don't touch the balance.",
                icon=":material/receipt_long:",
            )
        elif not recent:
            st.caption("No transactions in the current filters — check older dates.")
        else:
            for r in recent:
                st.markdown(
                    f"<div style='display:flex;justify-content:space-between;padding:0.35rem 0;"
                    f"border-bottom:1px solid #1E293B;'>"
                    f"<span>{r['date']} · <b>{r['description']}</b> "
                    f"<span style='color:#94A3B8'>· {r['category']} · {TypeLabels[r['type']]}</span></span>"
                    f"<span style='color:{'#34D399' if r['type'] in ('income', 'refund') else '#F87171'};"
                    f"font-weight:600;'>{inr(r['amount'])}</span></div>",
                    unsafe_allow_html=True,
                )

        priorities = pref.get("spending_priorities")
        if priorities:
            try:
                labels = ", ".join(json.loads(priorities))
            except (TypeError, ValueError):
                labels = priorities
            st.caption(f"Your spending priorities: {labels}")

        # AI insights: fetched only while the expander is open, cached, never blocking.
        expander = st.expander(":material/auto_awesome: AI insights", on_change="rerun")
        if expander.open:
            data = insights.get_insights(summary["id"], name, opening)
            if data is None:
                st.caption(
                    "AI insights are unavailable right now — set AI_API_KEY in .env "
                    "(any supported provider) to enable them."
                )
            else:
                if data.get("summary"):
                    st.markdown(f"**{data['summary']}**")
                for line in data.get("insights") or []:
                    st.markdown(f"- {line}")

        # Rule-based insights (Phase 5) — always available, no API key needed
        st.markdown("---")
        st.subheader(":material/analytics: Key Insights")
        render_dashboard_insights(summary["id"], opening, name)

        # ========== Budget Summary ==========
        st.markdown("---")
        current_month = insights.current_month_key()
        st.subheader(f":material/account_balance_wallet: Budget Summary — {current_month}")
        budget_overview = bm.get_budget_overview(summary["id"], current_month)

        if budget_overview["budget_count"] > 0:
            bcol1, bcol2, bcol3, bcol4 = st.columns(4)
            bcol1.metric("Total Budget", inr(budget_overview["total_budget"]))
            bcol2.metric("Spent", inr(budget_overview["total_spent"]))
            bcol3.metric("Remaining", inr(budget_overview["total_remaining"]))
            bcol4.metric("Utilization", f"{budget_overview['total_percentage']:.1f}%")

            if budget_overview["exceeded_count"] > 0:
                st.error(f"🔴 {budget_overview['exceeded_count']} budget(s) exceeded!")
            if budget_overview["critical_count"] > 0:
                st.warning(f"🟠 {budget_overview['critical_count']} budget(s) at 90%+")
            if budget_overview["warning_count"] > 0:
                st.warning(f"🟡 {budget_overview['warning_count']} budget(s) at 75%+")

            # Show individual budget statuses
            for budget in budget_overview["budgets"]:
                with st.container(border=True):
                    cols = st.columns([3, 1, 1])
                    alert = budget["alert"]
                    if alert == "exceeded":
                        cols[0].markdown(f"🔴 **{budget['name']}** ({budget['category']})")
                    elif alert in ("critical", "warning"):
                        cols[0].markdown(f"🟠 **{budget['name']}** ({budget['category']})")
                    else:
                        cols[0].markdown(f"🟢 **{budget['name']}** ({budget['category']})")
                    cols[1].markdown(f"Spent: **{inr(budget['spent'])}** / {inr(budget['limit'])}")
                    cols[2].markdown(f"{budget['percentage']:.1f}%")
                    st.progress(min(budget["percentage"] / 100, 1.0))
        else:
            st.caption("No budgets set for this month. Go to the Budgets page to create one.")

        # ========== Savings Goals Summary ==========
        st.markdown("---")
        st.subheader(":material/savings: Savings Goals")
        savings_summary = sm.get_active_goals_summary(summary["id"])

        if savings_summary["count"] > 0:
            scol1, scol2, scol3, scol4 = st.columns(4)
            scol1.metric("Active Goals", savings_summary["count"])
            scol2.metric("Total Target", inr(savings_summary["total_target"]))
            scol3.metric("Saved", inr(savings_summary["total_saved"]))
            remaining = savings_summary["total_target"] - savings_summary["total_saved"]
            scol4.metric("Remaining", inr(remaining))

            for goal in savings_summary["goals"]:
                with st.container(border=True):
                    cols = st.columns([3, 1, 1])
                    cols[0].markdown(f"🎯 **{goal['name']}**")
                    cols[1].markdown(f"{inr(goal['saved'])} / {inr(goal['target'])}")
                    cols[2].markdown(f"{goal['percentage']:.1f}%")
                    st.progress(min(goal["percentage"] / 100, 1.0))
        else:
            st.caption("No active savings goals. Go to the Savings Goals page to create one.")


def main():
    st.set_page_config(
        page_title=Config.APP_NAME,
        page_icon="💸",
        layout="wide",
        initial_sidebar_state="expanded",
    )

    apply_theme()

    if not init_db():
        st.error("Database could not be initialised. Check console output.")

    page = render_sidebar()

    if page == "dashboard":
        _render_dashboard()
    elif page == "ai_finance":
        render_ai_assistant()
    elif page == "transactions":
        render_transactions()
    elif page == "budgets":
        render_budgets()
    elif page == "savings":
        render_savings()
    elif page == "insights":
        render_insights()
    elif page == "settings":
        render_settings()


if __name__ == "__main__":
    main()
