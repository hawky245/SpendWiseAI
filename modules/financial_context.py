"""Financial Context Engine for SpendWise AI (Phase 7).

Gathers comprehensive financial context from the database for the AI assistant.
All calculations use existing modules — no AI provider logic here.
"""

from database import profiles, transactions as db_txns
from modules import balance_calculator as calc
from modules import budget_manager as bm
from modules import insights
from modules import savings_manager as sm


def get_financial_context(profile_id: int) -> dict:
    """Build complete financial context for a profile.

    Returns a dict with all relevant financial information.
    """
    profile_summary = profiles.get_active_profile_summary()
    name = profile_summary.get("name", "there") if profile_summary else "there"
    opening_balance = profile_summary.get("preference", {}).get("current_balance") or 0.0 if profile_summary else 0.0

    # Current balance breakdown
    breakdown = calc.balance_breakdown(profile_id, opening_balance)

    # Current month range
    month_start, month_end = calc.current_month_range()
    current_month_key = month_start[:7]
    current_month = calc.month_summary(profile_id, month_start, month_end)

    # Monthly summaries (last 6 months)
    monthly_summaries = _get_monthly_summaries(profile_id, limit=6)

    # Category-wise spending (current month)
    cat_data = db_txns.expense_by_category(profile_id, month_start, month_end)
    categories = [
        {"category": cat, "total": total, "count": count}
        for cat, total, count in cat_data
    ]

    # Budget context
    budget_overview = bm.get_budget_overview(profile_id, current_month_key)

    # Savings goals context
    savings_summary = sm.get_active_goals_summary(profile_id)

    # Recurring payments
    recurring = insights.recurring_expense_detection(profile_id, current_month_key)

    # Large transactions
    large_txns = insights.large_transactions(profile_id, current_month_key, top_n=5)

    # Spending by weekday
    weekday = insights.spending_by_weekday(profile_id, current_month_key)

    # Top merchants
    merchants = insights.merchant_frequency(profile_id, current_month_key, top_n=5)

    # User preferences
    pref = profile_summary.get("preference") if profile_summary else None
    spending_priorities = []
    financial_goals = ""
    minimum_balance = 0.0
    if pref:
        try:
            import json
            spending_priorities = json.loads(pref.get("spending_priorities") or "[]")
        except (TypeError, ValueError):
            spending_priorities = []
        financial_goals = pref.get("financial_goals") or ""
        minimum_balance = pref.get("minimum_balance") or 0.0

    from modules import financial_analysis

    monthly_averages = financial_analysis.surplus_summary(profile_id)

    return {
        "profile_name": name,
        "current_balance": breakdown["balance"],
        "opening_balance": breakdown["opening"],
        "all_time_income": breakdown["income"],
        "all_time_expenses": breakdown["expenses"],
        "all_time_refunds": breakdown["refunds"],
        "all_time_transfers": breakdown["transfers"],
        "transaction_count": breakdown["transaction_count"],
        "current_month": current_month_key,
        "month_start": month_start,
        "month_end": month_end,
        "monthly_income": current_month["income"],
        "monthly_expenses": current_month["expenses"],
        "monthly_refunds": current_month["refunds"],
        "monthly_net": current_month["net"],
        "monthly_transaction_count": current_month["count"],
        "monthly_summaries": monthly_summaries,
        "monthly_averages": monthly_averages,
        "categories": categories,
        "budget_overview": budget_overview,
        "savings_summary": savings_summary,
        "recurring_payments": recurring,
        "large_transactions": large_txns,
        "weekday_spending": weekday,
        "top_merchants": merchants,
        "spending_priorities": spending_priorities,
        "financial_goals": financial_goals,
        "minimum_balance": minimum_balance,
    }


def _get_monthly_summaries(profile_id: int, limit: int = 6) -> list:
    """Get monthly summaries for the last N months with data."""
    months = insights.get_available_months(profile_id)[:limit]
    summaries = []
    for mk in months:
        month_start, month_end = insights._month_range_from_key(mk)
        if month_start:
            monthly = calc.month_summary(profile_id, month_start, month_end)
            monthly["month_key"] = mk
            monthly["month_start"] = month_start
            monthly["month_end"] = month_end
            summaries.append(monthly)
    return summaries


def format_context_for_ai(context: dict) -> str:
    """Format financial context as a readable string for AI prompts."""
    lines = []

    lines.append(f"User: {context['profile_name']}")
    lines.append(f"Current Balance: ₹{context['current_balance']:,.2f}")
    lines.append(f"Opening Balance: ₹{context['opening_balance']:,.2f}")
    lines.append(f"All-time Income: ₹{context['all_time_income']:,.2f}")
    lines.append(f"All-time Expenses: ₹{context['all_time_expenses']:,.2f}")
    lines.append(f"All-time Refunds: ₹{context['all_time_refunds']:,.2f}")

    # Current month
    lines.append(f"\n--- Current Month ({context['current_month']}) ---")
    lines.append(f"Income: ₹{context['monthly_income']:,.2f}")
    lines.append(f"Expenses: ₹{context['monthly_expenses']:,.2f}")
    lines.append(f"Refunds: ₹{context['monthly_refunds']:,.2f}")
    lines.append(f"Net: ₹{context['monthly_net']:,.2f}")
    lines.append(f"Transactions: {context['monthly_transaction_count']}")

    # Monthly averages from real records — use these, not all-time totals, for
    # anything phrased as "per month" (an empty current month is legitimately ₹0).
    surplus = context["monthly_averages"]
    if surplus["history"]:
        lines.append("\n--- Monthly Averages (actual records) ---")
        lines.append(
            f"Months used: {', '.join(surplus['month_keys'])} "
            f"({'2+ months' if surplus['sufficient_data'] else 'limited data'})"
        )
        lines.append(f"Average income: ₹{surplus['avg_income']:,.2f}")
        lines.append(f"Average expenses: ₹{surplus['avg_expenses']:,.2f}")
        lines.append(f"Average refunds: ₹{surplus['avg_refunds']:,.2f}")
        lines.append(f"Average surplus: ₹{surplus['avg_net']:,.2f}")

    # Category breakdown
    if context["categories"]:
        lines.append("\n--- Category Spending This Month ---")
        for cat in context["categories"][:8]:
            lines.append(f"  {cat['category']}: ₹{cat['total']:,.2f} ({cat['count']} transactions)")

    # Budget overview
    budget = context["budget_overview"]
    if budget["budget_count"] > 0:
        lines.append("\n--- Budget Status (per category — each limit is independent) ---")
        lines.append(f"Sum of category budgets (reference only, NOT a spending limit): "
                     f"₹{budget['total_budget']:,.2f}")
        lines.append(f"Sum spent: ₹{budget['total_spent']:,.2f}")
        lines.append(f"Sum remaining: ₹{budget['total_remaining']:,.2f}")
        lines.append(f"Utilisation of the summed budgets: {budget['total_percentage']:.1f}%")
        lines.append("Categories WITHOUT a budget have no cap — never judge a purchase in one "
                     "category against another category's remaining amount.")
        for b in budget["budgets"]:
            alert_str = ""
            if b["alert"] == "exceeded":
                alert_str = " 🔴 EXCEEDED"
            elif b["alert"] == "critical":
                alert_str = " 🟠 90%+"
            elif b["alert"] == "warning":
                alert_str = " 🟡 75%+"
            lines.append(f"  {b['name']} ({b['category']}): ₹{b['spent']:,.2f} / ₹{b['limit']:,.2f} ({b['percentage']:.1f}%){alert_str}")

    # Savings goals
    savings = context["savings_summary"]
    if savings["count"] > 0:
        lines.append("\n--- Active Savings Goals ---")
        for g in savings["goals"]:
            remaining = g["target"] - g["saved"]
            lines.append(f"  {g['name']}: ₹{g['saved']:,.2f} / ₹{g['target']:,.2f} ({g['percentage']:.1f}%), Remaining: ₹{remaining:,.2f}")

    # Recurring payments
    if context["recurring_payments"]:
        lines.append("\n--- Recurring Payments Detected ---")
        for r in context["recurring_payments"][:5]:
            lines.append(f"  {r['description']}: ~₹{r['avg_amount']:,.2f}/month ({r['count']} payments, ~{r['interval_days']} days interval)")

    # Large transactions
    if context["large_transactions"]:
        lines.append("\n--- Unusually Large Transactions ---")
        for lt in context["large_transactions"][:3]:
            lines.append(f"  {lt['date']} - {lt['description']}: ₹{lt['amount']:,.2f} ({lt['category']})")

    # Top merchants
    if context["top_merchants"]:
        lines.append("\n--- Top Merchants ---")
        for m in context["top_merchants"]:
            lines.append(f"  {m['description']}: {m['count']} transactions")

    # Weekday pattern
    lines.append("\n--- Weekday Spending Averages ---")
    weekday_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    for i, name in enumerate(weekday_names):
        wd = context["weekday_spending"].get(name, {})
        if wd.get("count", 0) > 0:
            lines.append(f"  {name}: avg ₹{wd['avg']:,.2f} ({wd['count']} transactions)")

    # User preferences
    if context["spending_priorities"]:
        lines.append(f"\nSpending Priorities: {', '.join(context['spending_priorities'])}")
    if context["financial_goals"]:
        lines.append(f"Financial Goals: {context['financial_goals']}")
    if context["minimum_balance"] > 0:
        lines.append(f"Minimum Balance Preference: ₹{context['minimum_balance']:,.2f}")

    return "\n".join(lines)


def get_purchase_affordability_context(profile_id: int, purchase_amount: float,
                                       item: str = None) -> dict:
    """Affordability figures for a purchase — delegates to modules.financial_analysis.

    Kept as the context-layer view of one set of numbers (Python, never the model).
    """
    from modules import financial_analysis

    computed = financial_analysis.assess_purchase(profile_id, purchase_amount, item)
    overview = computed["budget_overview"]
    checks = computed["checks"]
    return {
        "purchase_amount": computed["amount"],
        "current_balance": computed["current_balance"],
        "estimated_balance_after": computed["balance_after"],
        "minimum_balance": computed["minimum_balance"],
        "monthly_budget_remaining": overview["total_remaining"] if overview else 0.0,
        "upcoming_savings_commitments": computed["goals"]["due_within_30_days"],
        "can_afford_by_balance": checks["by_balance"],
        "can_afford_by_minimum": checks["by_minimum_balance"],
        "can_afford_by_budget": checks["by_budget"] is not False,
        "overall_affordable": all(v is not False for v in checks.values()),
        "verdict": computed["verdict"],
        "verdict_label": computed["verdict_label"],
    }