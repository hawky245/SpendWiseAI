"""Financial analytics and insights for SpendWise AI (Phase 5).

Comprehensive rule-based insights using actual transaction data.
All calculations use Python — no AI provider required.
"""

import datetime
from collections import Counter, defaultdict
from typing import Optional


from database import transactions as db_txns
from modules import balance_calculator as calc
from modules.descriptions import clean_for_display


def _month_key(date_str: str) -> str:
    """Convert ISO date to YYYY-MM key."""
    try:
        return date_str[:7]
    except Exception:
        return ""


def _prev_month_key(month_key: str) -> Optional[str]:
    """Get previous month key (YYYY-MM)."""
    try:
        year, month = map(int, month_key.split("-"))
        if month == 1:
            return f"{year - 1}-12"
        return f"{year}-{month - 1:02d}"
    except Exception:
        return None


def _month_range_from_key(month_key: str) -> tuple:
    """Get (start_date, end_date) for a YYYY-MM key."""
    try:
        year, month = map(int, month_key.split("-"))
        start = datetime.date(year, month, 1)
        if month == 12:
            end = datetime.date(year + 1, 1, 1) - datetime.timedelta(days=1)
        else:
            end = datetime.date(year, month + 1, 1) - datetime.timedelta(days=1)
        return start.isoformat(), end.isoformat()
    except Exception:
        return "", ""


def current_month_key() -> str:
    """The actual calendar month as YYYY-MM — the single source for 'this month'.

    Derived from balance_calculator.current_month_range() so every 'this month'
    figure in the app shares one set of month boundaries, whatever the ledger
    contains. Never fall back to the newest month with transactions here.
    """
    month_start, _month_end = calc.current_month_range()
    return month_start[:7]


def get_available_months(profile_id: int) -> list:
    """Get list of months (YYYY-MM) that have transactions, sorted newest first."""
    all_txns = db_txns.list_transactions(profile_id)
    months = set()
    for txn in all_txns:
        mk = _month_key(txn["date"])
        if mk:
            months.add(mk)
    return sorted(months, reverse=True)


def monthly_analysis(profile_id: int, month_key: str) -> dict:
    """Comprehensive monthly financial analysis for a given month."""
    month_start, month_end = _month_range_from_key(month_key)
    if not month_start:
        return {}

    current = calc.month_summary(profile_id, month_start, month_end)
    prev_key = _prev_month_key(month_key)
    prev = {}
    if prev_key:
        p_start, p_end = _month_range_from_key(prev_key)
        prev = calc.month_summary(profile_id, p_start, p_end)

    net = current["income"] - current["expenses"] + current["refunds"]
    prev_net = prev.get("income", 0) - prev.get("expenses", 0) + prev.get("refunds", 0)

    mom_changes = {}
    for key in ("income", "expenses", "refunds"):
        curr_val = current.get(key, 0)
        prev_val = prev.get(key, 0)
        if prev_val != 0:
            mom_changes[key] = ((curr_val - prev_val) / prev_val) * 100
        elif curr_val != 0:
            mom_changes[key] = 100.0
        else:
            mom_changes[key] = 0.0

    return {
        "month_key": month_key,
        "month_start": month_start,
        "month_end": month_end,
        "income": current["income"],
        "expenses": current["expenses"],
        "refunds": current["refunds"],
        "net": net,
        "transaction_count": current["count"],
        "prev_income": prev.get("income", 0),
        "prev_expenses": prev.get("expenses", 0),
        "prev_refunds": prev.get("refunds", 0),
        "prev_net": prev_net,
        "mom_changes": mom_changes,
    }


def last_n_months_analysis(profile_id: int, n: int = 6) -> list:
    """Get monthly analysis for the last N months with transactions."""
    months = get_available_months(profile_id)[:n]
    return [monthly_analysis(profile_id, mk) for mk in months]


def category_analysis(profile_id: int, month_key: Optional[str] = None) -> dict:
    """Category-wise spending analysis."""
    date_from = date_to = None
    if month_key:
        date_from, date_to = _month_range_from_key(month_key)

    cat_data = db_txns.expense_by_category(profile_id, date_from, date_to)

    total = sum(t for _, t, _ in cat_data)
    categories = []
    for cat, total_amt, count in cat_data:
        pct = (total_amt / total * 100) if total > 0 else 0
        categories.append({
            "category": cat,
            "total": total_amt,
            "count": count,
            "percentage": pct,
        })

    highest = categories[0] if categories else None

    return {
        "categories": categories,
        "total_expenses": total,
        "highest_category": highest,
        "month_key": month_key,
    }


def category_trend(profile_id: int, category: str, months: int = 6) -> list:
    """Get monthly spending for a specific category over last N months."""
    month_keys = get_available_months(profile_id)[:months]
    trend = []
    for mk in month_keys:
        date_from, date_to = _month_range_from_key(mk)
        cat_data = db_txns.expense_by_category(profile_id, date_from, date_to)
        total = sum(t for c, t, _ in cat_data if c == category)
        trend.append({"month": mk, "total": total})
    return list(reversed(trend))  # chronological


def merchant_frequency(profile_id: int, month_key: Optional[str] = None, top_n: int = 10) -> list:
    """Most frequently used merchants/descriptions."""
    date_from = date_to = None
    if month_key:
        date_from, date_to = _month_range_from_key(month_key)

    txns = db_txns.list_transactions(
        profile_id, tx_types=["expense"], date_from=date_from, date_to=date_to
    )

    desc_counter = Counter(t["description"].strip().lower() for t in txns)
    return [
        {"description": desc.title(), "count": count}
        for desc, count in desc_counter.most_common(top_n)
    ]


def recurring_expense_detection(profile_id: int, month_key: Optional[str] = None) -> list:
    """Detect potential recurring expenses (subscriptions, regular payments).

    Looks for:
    - Same description (normalized)
    - Similar amounts (within 10%)
    - Regular intervals (approximately monthly)

    If month_key is provided, restricts to that month for finding candidates,
    but checks intervals across all available history.
    """
    date_from = date_to = None
    if month_key:
        date_from, date_to = _month_range_from_key(month_key)

    # Get candidates from the specified month (or all time if no month)
    candidates = db_txns.list_transactions(
        profile_id, tx_types=["expense", "refund"], date_from=date_from, date_to=date_to
    )

    # For interval checking, get ALL transactions for these descriptions across all time
    all_txns = db_txns.list_transactions(profile_id, tx_types=["expense", "refund"])
    if len(all_txns) < 2:
        return []

    # Group candidates by normalized description
    candidate_groups = defaultdict(list)
    for t in candidates:
        key = t["description"].strip().lower()
        candidate_groups[key].append(t)

    recurring = []
    for desc, candidate_items in candidate_groups.items():
        if len(candidate_items) < 2:
            continue

        # Check amounts are similar (within 15%)
        amounts = [i["amount"] for i in candidate_items]
        avg_amt = sum(amounts) / len(amounts)
        if max(amounts) > avg_amt * 1.15 or min(amounts) < avg_amt * 0.85:
            continue  # amounts vary too much

        # For interval checking, get ALL transactions with this description across ALL time
        all_items = [t for t in all_txns if t["description"].strip().lower() == desc]
        if len(all_items) < 2:
            continue

        # Check dates are roughly monthly
        dates = sorted(datetime.date.fromisoformat(i["date"]) for i in all_items)
        intervals = [(dates[i + 1] - dates[i]).days for i in range(len(dates) - 1)]
        if not intervals:
            continue

        # Most intervals should be 25-35 days (monthly-ish)
        monthly_intervals = sum(1 for d in intervals if 25 <= d <= 35)
        if monthly_intervals / len(intervals) < 0.5:
            continue  # not regular enough

        # Category check - subscriptions are likely recurring
        cats = set(i["category"] for i in all_items)
        is_subscription_cat = "Subscriptions" in cats

        recurring.append({
            "description": desc.title(),
            "category": candidate_items[0]["category"],
            "avg_amount": round(avg_amt, 2),
            "count": len(all_items),
            "date_range": f"{dates[0].isoformat()} to {dates[-1].isoformat()}",
            "interval_days": round(sum(intervals) / len(intervals)),
            "is_likely_subscription": is_subscription_cat,
            "transactions": candidate_items,
        })

    # Sort by count desc, then by amount desc
    recurring.sort(key=lambda x: (-x["count"], -x["avg_amount"]))
    return recurring


def large_transactions(profile_id: int, month_key: Optional[str] = None, top_n: int = 5) -> list:
    """Unusually large transactions in the period."""
    date_from = date_to = None
    if month_key:
        date_from, date_to = _month_range_from_key(month_key)

    txns = db_txns.list_transactions(
        profile_id, tx_types=["expense"], date_from=date_from, date_to=date_to
    )
    if not txns:
        return []

    amounts = [t["amount"] for t in txns]
    mean_amt = sum(amounts) / len(amounts)
    # "Large" = above mean + 1.5 * std (simple outlier detection)
    std_amt = (sum((a - mean_amt) ** 2 for a in amounts) / len(amounts)) ** 0.5
    threshold = mean_amt + 1.5 * std_amt

    large = [t for t in txns if t["amount"] > threshold]
    large.sort(key=lambda x: x["amount"], reverse=True)
    return [
        {
            "date": t["date"],
            "description": t["description"],
            "category": t["category"],
            "amount": t["amount"],
            "payment_method": t["payment_method"],
        }
        for t in large[:top_n]
    ]


def spending_by_day(profile_id: int, month_key: str) -> dict:
    """Daily spending totals for a month."""
    date_from, date_to = _month_range_from_key(month_key)
    txns = db_txns.list_transactions(
        profile_id, tx_types=["expense"], date_from=date_from, date_to=date_to
    )

    daily = defaultdict(float)
    for t in txns:
        daily[t["date"]] += t["amount"]

    # Fill missing days with 0
    start = datetime.date.fromisoformat(date_from)
    end = datetime.date.fromisoformat(date_to)
    current = start
    while current <= end:
        key = current.isoformat()
        if key not in daily:
            daily[key] = 0.0
        current += datetime.timedelta(days=1)

    return dict(sorted(daily.items()))


def spending_by_weekday(profile_id: int, month_key: str) -> dict:
    """Spending aggregated by day of week (0=Mon, 6=Sun)."""
    date_from, date_to = _month_range_from_key(month_key)
    txns = db_txns.list_transactions(
        profile_id, tx_types=["expense"], date_from=date_from, date_to=date_to
    )

    weekday_totals = defaultdict(float)
    weekday_counts = defaultdict(int)
    for t in txns:
        d = datetime.date.fromisoformat(t["date"])
        wd = d.weekday()  # 0=Mon
        weekday_totals[wd] += t["amount"]
        weekday_counts[wd] += 1

    weekday_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    return {
        weekday_names[wd]: {
            "total": weekday_totals[wd],
            "count": weekday_counts[wd],
            "avg": weekday_totals[wd] / weekday_counts[wd] if weekday_counts[wd] else 0,
        }
        for wd in range(7)
    }


def highest_spending_days(profile_id: int, month_key: str, top_n: int = 5) -> list:
    """Days with highest spending in a month."""
    daily = spending_by_day(profile_id, month_key)
    sorted_days = sorted(daily.items(), key=lambda x: x[1], reverse=True)
    return [
        {"date": d, "total": amt}
        for d, amt in sorted_days[:top_n]
        if amt > 0
    ]


def generate_insights(profile_id: int, month_key: Optional[str] = None) -> list:
    """Generate personalized rule-based insights from actual data.

    Each insight is a dict with: title, message, type (info/warning/success), icon.
    """
    insights = []

    # Get available months
    months = get_available_months(profile_id)
    if not months:
        return [{"title": "No Data", "message": "Add transactions to see insights.", "type": "info", "icon": ":material/info:"}]

    # Default to the real calendar month, not the newest month with activity
    if month_key is None:
        month_key = current_month_key()

    # Monthly analysis
    monthly = monthly_analysis(profile_id, month_key)
    if not monthly:
        return insights

    # 1. Net cash flow insight
    net = monthly["net"]
    if net > 0:
        insights.append({
            "title": "Positive Cash Flow",
            "message": f"You saved {inr(net)} this month — income exceeded expenses.",
            "type": "success",
            "icon": ":material/trending_up:",
        })
    elif net < 0:
        insights.append({
            "title": "Negative Cash Flow",
            "message": f"You spent {inr(abs(net))} more than you earned this month.",
            "type": "warning",
            "icon": ":material/trending_down:",
        })

    # 2. Month-over-month comparison
    mom = monthly["mom_changes"]
    if monthly["prev_expenses"] > 0:
        exp_change = mom.get("expenses", 0)
        if abs(exp_change) >= 10:
            direction = "increased" if exp_change > 0 else "decreased"
            insights.append({
                "title": "Expense Change",
                "message": f"Your expenses {direction} by {abs(exp_change):.0f}% compared to last month.",
                "type": "warning" if exp_change > 0 else "success",
                "icon": ":material/analytics:",
            })

    if monthly["prev_income"] > 0:
        inc_change = mom.get("income", 0)
        if abs(inc_change) >= 10:
            direction = "increased" if inc_change > 0 else "decreased"
            insights.append({
                "title": "Income Change",
                "message": f"Your income {direction} by {abs(inc_change):.0f}% compared to last month.",
                "type": "success" if inc_change > 0 else "info",
                "icon": ":material/attach_money:",
            })

    # 3. Category analysis
    cat_analysis = category_analysis(profile_id, month_key)
    if cat_analysis["highest_category"]:
        hc = cat_analysis["highest_category"]
        insights.append({
            "title": "Top Spending Category",
            "message": f"Your highest spending category is {hc['category']} at {inr(hc['total'])} ({hc['percentage']:.0f}% of expenses).",
            "type": "info",
            "icon": ":material/category:",
        })

    # Check for category-specific changes vs previous month
    if month_key != months[0] or len(months) > 1:  # has previous month
        prev_key = _prev_month_key(month_key)
        if prev_key:
            prev_cat = category_analysis(profile_id, prev_key)
            prev_cats = {c["category"]: c["total"] for c in prev_cat["categories"]}
            for cat in cat_analysis["categories"][:3]:  # top 3 categories
                cat_name = cat["category"]
                if cat_name in prev_cats and prev_cats[cat_name] > 0:
                    change = ((cat["total"] - prev_cats[cat_name]) / prev_cats[cat_name]) * 100
                    if abs(change) >= 20:
                        direction = "increased" if change > 0 else "decreased"
                        insights.append({
                            "title": f"{cat_name} Spending Change",
                            "message": f"{cat_name} spending {direction} by {abs(change):.0f}% vs last month ({inr(cat['total'])} vs {inr(prev_cats[cat_name])}).",
                            "type": "warning" if change > 0 else "success",
                            "icon": ":material/trending_up:" if change > 0 else ":material/trending_down:",
                        })

    # 4. Subscriptions / recurring
    recurring = recurring_expense_detection(profile_id, month_key)
    subs = [r for r in recurring if r["is_likely_subscription"]]
    if subs:
        total_subs = sum(r["avg_amount"] for r in subs)
        insights.append({
            "title": "Recurring Subscriptions",
            "message": f"You have {len(subs)} likely subscription(s) totalling ~{inr(total_subs)}/month.",
            "type": "info",
            "icon": ":material/subscriptions:",
        })
        for s in subs[:3]:
            insights.append({
                "title": f"Subscription: {s['description']}",
                "message": f"~{inr(s['avg_amount'])}/month, {s['count']} payments detected.",
                "type": "info",
                "icon": ":material/receipt_long:",
            })

    # 5. Large transactions
    large = large_transactions(profile_id, month_key)
    if large:
        insights.append({
            "title": "Large Expenses",
            "message": f"Found {len(large)} unusually large transaction(s) this month.",
            "type": "warning",
            "icon": ":material/warning:",
        })
        for lt in large[:2]:
            insights.append({
                "title": f"Large: {clean_for_display(lt['description'])}",
                "message": f"{inr(lt['amount'])} on {lt['date']} ({lt['category']}).",
                "type": "warning",
                "icon": ":material/receipt:",
            })

    # 6. Spending pattern - highest day (a single day's total, not a habit)
    tx_count = monthly.get("transaction_count", 0)
    if tx_count == 0:
        insights.append({
            "title": "No Activity This Month",
            "message": f"No transactions recorded for {month_key} yet — record some on the "
                       "Transactions page, or pick an earlier month to review history.",
            "type": "info",
            "icon": ":material/info:",
        })
        return insights
    if tx_count < 4:
        insights.append({
            "title": "Not Enough Data Yet",
            "message": "Pattern insights need at least a few transactions this month — "
                       f"only {tx_count} recorded so far, so we keep this honest.",
            "type": "info",
            "icon": ":material/info:",
        })
        return insights

    top_days = highest_spending_days(profile_id, month_key, top_n=1)
    if top_days:
        td = top_days[0]
        insights.append({
            "title": "Highest Spending Day",
            "message": f"Your highest single-day total was {td['date']} at {inr(td['total'])} "
                       "— one day's spending, not necessarily your typical pattern.",
            "type": "info",
            "icon": ":material/calendar_today:",
        })

    # 7. Weekday pattern — average across occurrences, needs more than one
    weekday = spending_by_weekday(profile_id, month_key)
    max_wd = max(weekday.items(), key=lambda x: x[1]["avg"])
    if max_wd[1]["total"] > 0 and max_wd[1]["count"] >= 2:
        insights.append({
            "title": "Most Expensive Weekday",
            "message": f"On average you spend the most on {max_wd[0]}s "
                       f"(avg {inr(max_wd[1]['avg'])} across {max_wd[1]['count']} "
                       f"{max_wd[0]}s this month).",
            "type": "info",
            "icon": ":material/event:",
        })

    # 8. Merchant frequency — only claim a pattern when it repeats
    merchants = merchant_frequency(profile_id, month_key, top_n=1)
    if merchants and merchants[0]["count"] >= 2:
        m = merchants[0]
        insights.append({
            "title": "Most Frequent Merchant",
            "message": f"'{clean_for_display(m['description'])}' appears {m['count']} "
                       "time(s) this month.",
            "type": "info",
            "icon": ":material/store:",
        })

    return insights


def inr(value: float) -> str:
    """Format as Indian Rupees."""
    return f"₹{value:,.2f}"


def get_dashboard_summary(profile_id: int, opening_balance: float,
                          month_key: Optional[str] = None) -> dict:
    """Compact Dashboard summary for one month — the real calendar month by default.

    Monthly figures always describe `month_key` (never the latest month that
    happens to have data), so they match the Dashboard's own metric row; an
    empty month reports zeros. The balance stays full-history.
    """
    month_key = month_key or current_month_key()
    monthly = monthly_analysis(profile_id, month_key)
    cat_analysis = category_analysis(profile_id, month_key)

    breakdown = calc.balance_breakdown(profile_id, opening_balance)

    # One key insight for dashboard
    insights = generate_insights(profile_id, month_key)
    top_insight = insights[0] if insights else None

    return {
        "current_month": month_key,
        "month_key": month_key,
        "monthly_income": monthly["income"],
        "monthly_expenses": monthly["expenses"],
        "monthly_refunds": monthly["refunds"],
        "monthly_net": monthly["net"],
        "current_balance": breakdown["balance"],
        "top_category": cat_analysis["highest_category"]["category"] if cat_analysis["highest_category"] else None,
        "top_category_amount": cat_analysis["highest_category"]["total"] if cat_analysis["highest_category"] else 0,
        "top_insight": top_insight,
        "transaction_count": monthly["transaction_count"],
        "has_activity": monthly["transaction_count"] > 0,
    }


# ===================== CACHED AI INSIGHTS (Phase 3, kept for compatibility) =====================

import streamlit as st
from ai import ai_client
from modules.ai_exceptions import AIError


@st.cache_data(ttl=300, show_spinner=False)
def _fetch_ai_insights(profile_id, name, opening, signature):
    """Legacy: AI-powered dashboard insights (Phase 3). Optional, degrades gracefully."""
    try:
        orchestrator = ai_client.get_orchestrator()
    except AIError:
        return None

    month_start, month_end = calc.current_month_range()
    breakdown = calc.balance_breakdown(profile_id, opening)
    month = calc.month_summary(profile_id, month_start, month_end)
    by_category = db_txns.expense_by_category(profile_id)
    figures = (
        f"Opening balance: {opening:.2f}. Current balance: {breakdown['balance']:.2f}. "
        f"All-time income {breakdown['income']:.2f}, expenses {breakdown['expenses']:.2f}, "
        f"refunds {breakdown['refunds']:.2f} across {breakdown['transaction_count']} transactions. "
        f"This month ({month_start}..{month_end}): income {month['income']:.2f}, "
        f"expenses {month['expenses']:.2f}. "
        f"Expenses by category: "
        + (", ".join(f"{c} {t:.2f} ({n})" for c, t, n in by_category) or "none yet")
        + "."
    )
    try:
        return orchestrator.generate_insights(figures)
    except AIError:
        return None


def get_insights(profile_id, name, opening_balance):
    """Legacy: {"summary", "insights"} or None when unavailable. Cached 5 min per ledger state."""
    if profile_id is None:
        return None
    signature = db_txns.ledger_signature(profile_id)
    return _fetch_ai_insights(profile_id, name, opening_balance or 0.0, signature)


def clear_cache():
    _fetch_ai_insights.clear()