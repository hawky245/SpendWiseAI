"""Insights page: financial analytics and personalized insights (Phase 5).

Clean, uncluttered layout with dark navy/teal theme matching the app.
"""

import datetime

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from database import profiles
from modules import insights as ins
from modules.descriptions import clean_for_display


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
        key="insights_month_select",
    )
    return months[selected]


def _select_current_month(months: list, current_key: str):
    """Callback for the This Month button: callbacks run before widgets are
    instantiated on the next script run, so setting the selector's state here
    is the safe way to change it programmatically."""
    st.session_state.insights_month_select = months.index(current_key)


def _summary_cards(monthly: dict, opening: float):
    """Financial summary metric cards."""
    cols = st.columns(4)
    cols[0].metric("Income", inr(monthly["income"]))
    cols[1].metric("Expenses", inr(monthly["expenses"]))
    cols[2].metric("Refunds", inr(monthly["refunds"]))
    net_color = "normal" if monthly["net"] >= 0 else "inverse"
    cols[3].metric("Net Cash Flow", inr(monthly["net"]), delta_color=net_color)

    # Previous month comparison
    if monthly.get("prev_expenses", 0) > 0:
        st.caption(
            f"vs Last Month: Income {monthly['mom_changes'].get('income', 0):+.1f}% · "
            f"Expenses {monthly['mom_changes'].get('expenses', 0):+.1f}% · "
            f"Refunds {monthly['mom_changes'].get('refunds', 0):+.1f}%"
        )


def _income_vs_expense_chart(monthly_data: list):
    """Monthly income vs expense bar chart (last 6 months)."""
    if not monthly_data:
        return None

    months = [m["month_key"] for m in monthly_data]
    months_display = [f"{m[5:]}/{m[:4]}" for m in months]  # MM/YYYY
    income = [m["income"] for m in monthly_data]
    expenses = [m["expenses"] for m in monthly_data]
    net = [m["net"] for m in monthly_data]

    fig = go.Figure()
    fig.add_trace(go.Bar(
        name="Income",
        x=months_display,
        y=income,
        marker_color="#34D399",
        hovertemplate="%{x}<br>Income: ₹%{y:,.2f}<extra></extra>",
    ))
    fig.add_trace(go.Bar(
        name="Expenses",
        x=months_display,
        y=expenses,
        marker_color="#F87171",
        hovertemplate="%{x}<br>Expenses: ₹%{y:,.2f}<extra></extra>",
    ))
    fig.add_trace(go.Scatter(
        name="Net",
        x=months_display,
        y=net,
        mode="lines+markers",
        line=dict(color="#14B8A6", width=3),
        marker=dict(size=8),
        hovertemplate="%{x}<br>Net: ₹%{y:,.2f}<extra></extra>",
        yaxis="y",
    ))

    fig.update_layout(
        barmode="group",
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#FFFFFF"),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(l=40, r=20, t=40, b=40),
        height=350,
        xaxis=dict(gridcolor="#1E293B", title=""),
        yaxis=dict(gridcolor="#1E293B", title="Amount (₹)"),
    )
    return fig


def _category_breakdown_chart(cat_analysis: dict):
    """Category spending pie chart."""
    if not cat_analysis["categories"]:
        return None

    cats = [c["category"] for c in cat_analysis["categories"]]
    totals = [c["total"] for c in cat_analysis["categories"]]

    fig = go.Figure(data=[go.Pie(
        labels=cats,
        values=totals,
        hole=0.5,
        marker=dict(colors=px.colors.qualitative.Set3),
        textinfo="label+percent",
        textfont=dict(color="#FFFFFF", size=12),
        hovertemplate="%{label}<br>₹%{value:,.2f} (%{percent})<extra></extra>",
    )])

    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#FFFFFF"),
        margin=dict(l=20, r=20, t=20, b=20),
        height=300,
        showlegend=True,
        legend=dict(orientation="v", yanchor="middle", y=0.5, xanchor="left", x=1.05),
    )
    return fig


def _category_bar_chart(cat_analysis: dict):
    """Horizontal bar chart for category spending."""
    if not cat_analysis["categories"]:
        return None

    cats = [c["category"] for c in cat_analysis["categories"]]
    totals = [c["total"] for c in cat_analysis["categories"]]
    percentages = [c["percentage"] for c in cat_analysis["categories"]]

    fig = go.Figure(go.Bar(
        x=totals,
        y=cats,
        orientation="h",
        marker_color="#14B8A6",
        text=[f"₹{t:,.0f} ({p:.0f}%)" for t, p in zip(totals, percentages)],
        textposition="outside",
        textfont=dict(color="#FFFFFF", size=11),
        hovertemplate="%{y}<br>₹%{x:,.2f}<extra></extra>",
    ))

    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#FFFFFF"),
        margin=dict(l=100, r=20, t=20, b=40),
        height=max(250, len(cats) * 35 + 50),
        xaxis=dict(gridcolor="#1E293B", title="Amount (₹)"),
        yaxis=dict(title="", autorange="reversed"),
    )
    return fig


def _spending_trend_chart(monthly_data: list):
    """Monthly spending trend line chart."""
    if not monthly_data or len(monthly_data) < 2:
        return None

    months = [m["month_key"] for m in monthly_data]
    months_display = [f"{m[5:]}/{m[:4]}" for m in months]
    expenses = [m["expenses"] for m in monthly_data]
    income = [m["income"] for m in monthly_data]

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        name="Expenses",
        x=months_display,
        y=expenses,
        mode="lines+markers",
        line=dict(color="#F87171", width=3),
        marker=dict(size=8, color="#F87171"),
        fill="tozeroy",
        fillcolor="rgba(248, 113, 113, 0.1)",
        hovertemplate="%{x}<br>Expenses: ₹%{y:,.2f}<extra></extra>",
    ))
    fig.add_trace(go.Scatter(
        name="Income",
        x=months_display,
        y=income,
        mode="lines+markers",
        line=dict(color="#34D399", width=3),
        marker=dict(size=8, color="#34D399"),
        hovertemplate="%{x}<br>Income: ₹%{y:,.2f}<extra></extra>",
    ))

    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#FFFFFF"),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(l=40, r=20, t=20, b=40),
        height=300,
        xaxis=dict(gridcolor="#1E293B", title=""),
        yaxis=dict(gridcolor="#1E293B", title="Amount (₹)"),
    )
    return fig


def _daily_spending_chart(profile_id: int, month_key: str):
    """Daily spending bar chart for a month."""
    daily = ins.spending_by_day(profile_id, month_key)
    if not daily:
        return None

    dates = list(daily.keys())
    amounts = list(daily.values())

    fig = go.Figure(go.Bar(
        x=dates,
        y=amounts,
        marker_color="#14B8A6",
        hovertemplate="%{x}<br>₹%{y:,.2f}<extra></extra>",
    ))

    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#FFFFFF"),
        margin=dict(l=40, r=20, t=20, b=40),
        height=250,
        xaxis=dict(gridcolor="#1E293B", title="", tickformat="%d %b"),
        yaxis=dict(gridcolor="#1E293B", title="Spending (₹)"),
    )
    return fig


def _weekday_spending_chart(profile_id: int, month_key: str):
    """Weekday spending bar chart."""
    weekday = ins.spending_by_weekday(profile_id, month_key)
    days = list(weekday.keys())
    avgs = [weekday[d]["avg"] for d in days]

    fig = go.Figure(go.Bar(
        x=days,
        y=avgs,
        marker_color="#14B8A6",
        text=[f"₹{a:,.0f}" for a in avgs],
        textposition="outside",
        textfont=dict(color="#FFFFFF", size=11),
        hovertemplate="%{x}<br>Avg: ₹%{y:,.2f}<extra></extra>",
    ))

    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#FFFFFF"),
        margin=dict(l=40, r=20, t=20, b=40),
        height=250,
        xaxis=dict(gridcolor="#1E293B", title=""),
        yaxis=dict(gridcolor="#1E293B", title="Avg Spending (₹)"),
    )
    return fig


def _icon_for_html(icon_str: str) -> str:
    """Material icon tokens are NOT processed inside raw HTML — map the few
    insight-card icons to Unicode glyphs so cards never show raw strings."""
    name = icon_str.strip().strip(":").replace("material/", "")
    return {
        "trending_up": "📈", "trending_down": "📉", "category": "🗂️",
        "calendar_today": "📅", "event": "🗓️", "store": "🏪",
        "subscriptions": "🔁", "receipt": "🧾", "receipt_long": "🧾",
        "warning": "⚠️", "analytics": "📊", "attach_money": "💰",
        "info": "ℹ️",
    }.get(name, "💡")


def _insight_card(insight: dict):
    """Render a single insight card."""
    type_colors = {
        "success": ("#10B981", "#065F46"),
        "warning": ("#F59E0B", "#92400E"),
        "info": ("#3B82F6", "#1E3A8A"),
    }
    border_color, bg_color = type_colors.get(insight["type"], type_colors["info"])

    st.markdown(
        f"""
        <div style="
            border-left: 4px solid {border_color};
            background: linear-gradient(90deg, {bg_color}22, transparent);
            padding: 1rem;
            border-radius: 8px;
            margin: 0.5rem 0;
        ">
            <div style="display: flex; align-items: center; gap: 0.5rem; margin-bottom: 0.25rem;">
                <span style="font-size: 1.2rem;">{_icon_for_html(insight['icon'])}</span>
                <strong style="color: {border_color};">{insight['title']}</strong>
            </div>
            <p style="margin: 0; color: #E2E8F0;">{insight['message']}</p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_insights():
    st.title(":material/analytics: Financial Insights")

    profile_id, opening, name = _context()
    if profile_id is None:
        st.info(
            "Complete the quick onboarding on the Dashboard first — insights need your financial profile.",
            icon=":material/person_add:",
        )
        return

    months = ins.get_available_months(profile_id)
    if not months:
        st.info(
            "No transactions yet — add some on the Transactions page to see insights.",
            icon=":material/receipt_long:",
        )
        return

    # Month selector — the current month is always offered, even with no
    # transactions yet, so "This Month" can select it without errors.
    current_key = ins.current_month_key()
    selector_months = list(months)
    if current_key not in selector_months:
        selector_months.insert(0, current_key)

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

    if selected_month == current_key and current_key not in months:
        st.caption("No transactions recorded in the current month yet — showing an empty month.")

    if not selected_month:
        return

    # Get data for selected month
    monthly = ins.monthly_analysis(profile_id, selected_month)
    cat_analysis = ins.category_analysis(profile_id, selected_month)
    monthly_data = ins.last_n_months_analysis(profile_id, 6)

    st.markdown("---")

    # ========== SECTION 1: Financial Summary Cards ==========
    st.subheader(":material/account_balance: Monthly Summary")
    _summary_cards(monthly, opening)

    st.markdown("---")

    # ========== SECTION 2: Charts Row 1 ==========
    col1, col2 = st.columns([2, 1])

    with col1:
        st.subheader(":material/bar_chart: Income vs Expenses (6 Months)")
        fig = _income_vs_expense_chart(monthly_data)
        if fig:
            st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
        else:
            st.info("Need at least 1 month of data for this chart.")

    with col2:
        st.subheader(":material/pie_chart: Spending by Category")
        fig = _category_breakdown_chart(cat_analysis)
        if fig:
            st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
        else:
            st.info("No expense data for this month.")

    # ========== SECTION 3: Charts Row 2 ==========
    col1, col2 = st.columns(2)

    with col1:
        st.subheader(":material/trending_up: Monthly Spending Trend")
        fig = _spending_trend_chart(monthly_data)
        if fig:
            st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
        else:
            st.info("Need at least 2 months of data for trend.")

    with col2:
        st.subheader(":material/category: Category Breakdown")
        fig = _category_bar_chart(cat_analysis)
        if fig:
            st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
        else:
            st.info("No category data for this month.")

    # ========== SECTION 4: Daily & Weekly Patterns ==========
    st.markdown("---")
    col1, col2 = st.columns(2)

    with col1:
        st.subheader(":material/calendar_month: Daily Spending")
        fig = _daily_spending_chart(profile_id, selected_month)
        if fig:
            st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
        else:
            st.info("No daily spending data.")

    with col2:
        st.subheader(":material/calendar_view_week: Avg Spending by Weekday")
        fig = _weekday_spending_chart(profile_id, selected_month)
        if fig:
            st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
        else:
            st.info("No weekday data.")

    # ========== SECTION 5: Top Merchants ==========
    st.markdown("---")
    st.subheader(":material/store: Top Merchants")
    merchants = ins.merchant_frequency(profile_id, selected_month, top_n=10)
    if merchants:
        df = pd.DataFrame(merchants)
        df["description"] = df["description"].map(clean_for_display)
        df.columns = ["Merchant", "Transactions"]
        st.dataframe(df, hide_index=True, width="stretch", height=min(300, len(df) * 35 + 38))
    else:
        st.info("No merchant data for this month.")

    # ========== SECTION 6: Recurring Payments ==========
    st.markdown("---")
    st.subheader(":material/repeat: Potential Recurring Payments")
    recurring = ins.recurring_expense_detection(profile_id, selected_month)
    if recurring:
        for r in recurring:
            with st.container(border=True):
                cols = st.columns([3, 1, 1, 1])
                cols[0].markdown(f"**{clean_for_display(r['description'])}** ({r['category']})")
                cols[1].markdown(f"Avg: **{inr(r['avg_amount'])}**")
                cols[2].markdown(f"{r['count']} payments")
                cols[3].markdown(f"~{r['interval_days']} days")
                if r["is_likely_subscription"]:
                    st.caption("🔁 Likely subscription — appears regularly with consistent amount")
    else:
        st.info("No recurring patterns detected (need at least 2 similar transactions at monthly intervals).")

    # ========== SECTION 7: Large Transactions ==========
    st.markdown("---")
    st.subheader(":material/warning: Unusually Large Expenses")
    large = ins.large_transactions(profile_id, selected_month, top_n=5)
    if large:
        for lt in large:
            with st.container(border=True):
                cols = st.columns([3, 1, 1, 1])
                cols[0].markdown(f"**{clean_for_display(lt['description'])}** ({lt['category']})")
                cols[1].markdown(f"**{inr(lt['amount'])}**")
                cols[2].markdown(lt["date"])
                cols[3].markdown(lt["payment_method"])
    else:
        st.info("No unusually large transactions detected (based on statistical outlier threshold).")

    # ========== SECTION 8: Personalized Insights ==========
    st.markdown("---")
    st.subheader(":material/lightbulb: Personalized Insights")
    insights = ins.generate_insights(profile_id, selected_month)
    if insights:
        for insight in insights:
            _insight_card(insight)
    else:
        st.info("Add more transactions to generate personalized insights.")

    # ========== Footer ==========
    st.markdown("---")
    st.caption(
        f"Insights generated from {len(months)} month(s) of transaction data · "
        "All calculations use your actual transaction records · "
        "No external AI required"
    )


# For dashboard integration
def render_dashboard_insights(profile_id: int, opening: float, name: str):
    """Compact insights for the Dashboard page.

    'This Month' here is insights.current_month_key() — the real calendar month,
    the same boundaries the Dashboard metric row uses.
    """
    summary = ins.get_dashboard_summary(profile_id, opening)
    month_key = summary["month_key"]
    month_label = datetime.date.fromisoformat(f"{month_key}-01").strftime("%B %Y")

    col1, col2 = st.columns(2)
    col1.metric(f"Income · {month_label}", inr(summary["monthly_income"]))
    col2.metric(f"Expenses · {month_label}", inr(summary["monthly_expenses"]))

    net = summary["monthly_net"]
    delta_color = "normal" if net >= 0 else "inverse"
    st.metric("Net Cash Flow", inr(net), delta_color=delta_color)

    if not summary["has_activity"]:
        st.info(
            f"No transactions recorded for {month_label} yet, so these figures are zero. "
            "Earlier months stay available on the Insights page.",
            icon=":material/event_busy:",
        )
        if st.button(":material/analytics: View Full Insights", width="stretch",
                     on_click=_go_to_insights_page):
            pass
        return

    if summary["monthly_refunds"]:
        st.caption(f"Includes {inr(summary['monthly_refunds'])} of refunds; transfers are excluded.")
    if summary["top_category"]:
        st.caption(f"Top category: **{summary['top_category']}** ({inr(summary['top_category_amount'])})")

    if summary["top_insight"]:
        _insight_card(summary["top_insight"])

    if st.button(":material/analytics: View Full Insights", width="stretch",
                 on_click=_go_to_insights_page):
        pass


def _go_to_insights_page():
    """Callback (runs before the rerun): move the single sidebar selector to Insights."""
    st.session_state.nav_select = "Insights"