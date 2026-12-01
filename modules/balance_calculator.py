"""Balance calculation for SpendWise AI (Phase 2).

Current Balance = Opening Balance + Income - Expenses + Refunds
Transfers are excluded: money moved between your own accounts changes
neither the total. The opening balance is the amount captured during
onboarding and is never modified by transaction activity. Expected or
recurring income sources from onboarding are planning data, not money
received, so they never enter this calculation.
"""

from database import transactions


def compute_balance(opening, income=0.0, expenses=0.0, refunds=0.0):
    return (opening or 0.0) + (income or 0.0) - (expenses or 0.0) + (refunds or 0.0)


def balance_breakdown(profile_id, opening_balance):
    """Current balance with its components, from actual transactions only."""
    totals = transactions.type_totals(profile_id)
    income = totals.get("income", (0.0, 0))[0]
    expenses = totals.get("expense", (0.0, 0))[0]
    refunds = totals.get("refund", (0.0, 0))[0]
    transfers = totals.get("transfer", (0.0, 0))[0]
    balance = compute_balance(opening_balance, income, expenses, refunds)
    return {
        "opening": opening_balance or 0.0,
        "income": income,
        "expenses": expenses,
        "refunds": refunds,
        "transfers": transfers,  # excluded from balance, shown for transparency
        "balance": balance,
        "transaction_count": sum(t[1] for t in totals.values()),
    }


def month_summary(profile_id, month_start, month_end):
    income, expenses, refunds, count = transactions.month_totals(
        profile_id, month_start, month_end
    )
    return {
        "income": income,
        "expenses": expenses,
        "refunds": refunds,
        "net": income - expenses + refunds,
        "count": count,
    }


def current_month_range(today=None):
    import datetime

    today = today or datetime.date.today()
    start = today.replace(day=1)
    if today.month == 12:
        end = today.replace(year=today.year + 1, month=1, day=1) - datetime.timedelta(days=1)
    else:
        end = today.replace(month=today.month + 1, day=1) - datetime.timedelta(days=1)
    return start.isoformat(), end.isoformat()
