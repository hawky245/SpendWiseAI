"""Deterministic purchase-affordability and savings-capacity analysis (Phase 7).

Everything here is computed from the ledger with Python — the AI provider only
explains these numbers afterwards. No Streamlit imports, so it is unit-testable.

Verdict rules (documented, ordered, first match wins):

purchase_affordability
1. cost > current balance                -> not_recommended (deficit)
2. balance - cost < minimum_balance      -> not_recommended (breaks the user's floor)
3. cost > remaining budget of the item's OWN category -> caution
   (a category budget never borrows from another category: when the item's category
   has no budget, budgets do not constrain the verdict at all)
4. cost > funds still needed for active savings goals -> caution
5. cost > average monthly surplus        -> caution
6. otherwise                             -> affordable

savings_capacity
- needs >= 2 months of real transactions, and at least one month with income,
  otherwise it reports insufficient data instead of guessing.
- suggestion = average monthly surplus (income - expenses + refunds, transfers
  excluded), rounded DOWN to the nearest ₹100 and capped by the cash available
  above the minimum-balance floor. A negative surplus suggests ₹0 and names the gap.
"""

import datetime

from database import profiles
from database.db import create_connection
from modules import balance_calculator as calc
from modules import budget_manager as bm
from modules import insights
from modules import savings_manager as sm
from modules.transaction_parser import classify_expense_category, extract_amount

VERDICT_AFFORDABLE = "affordable"
VERDICT_CAUTION = "caution"
VERDICT_NOT_RECOMMENDED = "not_recommended"

VERDICT_LABELS = {
    VERDICT_AFFORDABLE: "Affordable",
    VERDICT_CAUTION: "Affordable with caution",
    VERDICT_NOT_RECOMMENDED: "Not recommended",
}

ROUND_TO = 100.0


def _inr(value):
    return f"₹{value:,.2f}"


def money_from_text(text):
    """Amount explicitly named in a question ('headphones for ₹2,000' -> 2000.0)."""
    amount = extract_amount(text or "")
    return float(amount) if amount else None


def _preference_row(profile_id):
    """(current_balance, minimum_balance, monthly_savings_target) for this profile."""
    summary = profiles.get_active_profile_summary()
    if summary and summary.get("id") == profile_id:
        pref = summary.get("preference") or {}
        return (pref.get("current_balance") or 0.0, pref.get("minimum_balance") or 0.0,
                pref.get("monthly_savings_target") or 0.0)

    conn = create_connection()
    if conn is None:
        return 0.0, 0.0, 0.0
    try:
        row = conn.execute(
            "SELECT current_balance, minimum_balance, monthly_savings_target "
            "FROM financial_preference WHERE profile_id = ?",
            (profile_id,),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return 0.0, 0.0, 0.0
    return row[0] or 0.0, row[1] or 0.0, row[2] or 0.0


def monthly_history(profile_id, max_months=3):
    """Per-month real figures for the newest months that have transactions.

    The ongoing calendar month is dropped when older months are available: a
    half-finished month would drag any average down.
    """
    month_keys = insights.get_available_months(profile_id)
    if not month_keys:
        return []

    current = insights.current_month_key()
    usable = [mk for mk in month_keys if mk != current] or month_keys[:1]
    usable = usable[:max_months]

    history = []
    for mk in usable:
        start, end = insights._month_range_from_key(mk)
        if not start:
            continue
        summary = calc.month_summary(profile_id, start, end)
        history.append({
            "month_key": mk,
            "income": summary["income"],
            "expenses": summary["expenses"],
            "refunds": summary["refunds"],
            "net": summary["net"],
            "count": summary["count"],
        })
    return history


def _average(values):
    return sum(values) / len(values) if values else 0.0


def _history_phrase(months_used):
    return ("You have no transactions on record yet" if months_used == 0
            else f"You have only {months_used} month(s) of transactions on record")


def surplus_summary(profile_id, max_months=3):
    """Average monthly income/expenses/surplus from actual transaction records."""
    history = monthly_history(profile_id, max_months=max_months)
    months_with_income = [m for m in history if m["income"] > 0]
    avg_income = _average([m["income"] for m in history])
    avg_expenses = _average([m["expenses"] for m in history])
    avg_refunds = _average([m["refunds"] for m in history])
    avg_net = _average([m["net"] for m in history])
    sufficient = len(history) >= 2 and bool(months_with_income)
    return {
        "history": history,
        "month_keys": [m["month_key"] for m in history],
        "months_used": len(history),
        "avg_income": avg_income,
        "avg_expenses": avg_expenses,
        "avg_refunds": avg_refunds,
        "avg_net": avg_net,
        "best_month_net": max((m["net"] for m in history), default=0.0),
        "sufficient_data": sufficient,
    }


def _budget_picture(profile_id, month_key):
    overview = bm.get_budget_overview(profile_id, month_key)
    return overview if overview["budget_count"] else None


def _goal_commitment(profile_id):
    """Funds still needed for active goals, and a per-month figure when dated."""
    summary = sm.get_active_goals_summary(profile_id)
    remaining = sum(max(0.0, g["target"] - g["saved"]) for g in summary["goals"])
    per_month = 0.0
    today = datetime.date.today()
    for goal in summary["goals"]:
        left = max(0.0, goal["target"] - goal["saved"])
        if not left or not goal.get("target_date"):
            continue
        try:
            deadline = datetime.date.fromisoformat(goal["target_date"])
        except ValueError:
            continue
        months_left = max(1, round((deadline - today).days / 30.0))
        per_month += left / months_left
    due_soon = 0.0
    for goal in summary["goals"]:
        days = _days_until(goal.get("target_date"))
        if days is not None and 0 <= days <= 30:
            due_soon += max(0.0, goal["target"] - goal["saved"])

    return {
        "count": summary["count"],
        "goals": summary["goals"],
        "remaining_total": remaining,
        "needed_per_month": per_month,
        "due_within_30_days": due_soon,
    }


def _days_until(iso_date):
    if not iso_date:
        return None
    try:
        return (datetime.date.fromisoformat(iso_date) - datetime.date.today()).days
    except (TypeError, ValueError):
        return None


def assess_purchase(profile_id, amount, item=None, opening_balance=None):
    """Single-purchase assessment. See assess_purchases for the shared engine."""
    return assess_purchases(profile_id, [{"description": item, "amount": amount}],
                            opening_balance=opening_balance)


def assess_purchases(profile_id, items, opening_balance=None):
    """Verdict + every figure behind a set of proposed purchases.

    The combined cost drives the balance, minimum-balance and savings-goal checks,
    while each category is judged only against its OWN budget (items sharing a
    category share that category's remaining amount).
    """
    purchases = [{"description": (item.get("description") or "this purchase").strip(),
                  "amount": float(item["amount"])} for item in items]
    if not purchases:
        raise ValueError("assess_purchases needs at least one item")
    total = sum(purchase["amount"] for purchase in purchases)
    plural = len(purchases) > 1

    stored_opening, minimum_balance, savings_target = _preference_row(profile_id)
    opening = stored_opening if opening_balance is None else float(opening_balance)
    breakdown = calc.balance_breakdown(profile_id, opening)
    balance = breakdown["balance"]
    after = balance - total

    month_key = insights.current_month_key()
    month_label = datetime.date.fromisoformat(f"{month_key}-01").strftime("%B %Y")
    budget_overview = _budget_picture(profile_id, month_key)
    budgets_by_category = ({entry["category"]: entry
                            for entry in budget_overview["budgets"]} if budget_overview else {})
    surplus = surplus_summary(profile_id)
    goals = _goal_commitment(profile_id)

    for purchase in purchases:
        purchase["category"] = classify_expense_category(purchase["description"])

    # One budget line per category, carrying every item that lands in it.
    groups = {}
    for purchase in purchases:
        group = groups.setdefault(purchase["category"], {
            "category": purchase["category"], "subtotal": 0.0, "items": [],
            "budget": budgets_by_category.get(purchase["category"]),
        })
        group["subtotal"] += purchase["amount"]
        group["items"].append(purchase["description"])
    group_list = list(groups.values())
    for group in group_list:
        group["within_budget"] = (None if group["budget"] is None
                                  else group["subtotal"] <= group["budget"]["remaining"])
        for purchase in purchases:
            if purchase["category"] == group["category"]:
                purchase["budget_configured"] = group["budget"] is not None

    other_budgets = [entry for entry in budgets_by_category.values()
                     if entry["category"] not in groups]

    checks = {
        "by_balance": total <= balance,
        "by_minimum_balance": after >= minimum_balance,
        "by_budget": True,
        "by_savings_goals": True,
        "by_monthly_surplus": True,
    }
    reasons = []
    warnings = []
    recommendations = []
    verdict = VERDICT_AFFORDABLE

    if not checks["by_balance"]:
        verdict = VERDICT_NOT_RECOMMENDED
        reasons.append(
            f"{_inr(total)} costs more than your current balance of {_inr(balance)} — "
            f"you'd be {_inr(abs(after))} in deficit."
        )
    elif not checks["by_minimum_balance"]:
        verdict = VERDICT_NOT_RECOMMENDED
        reasons.append(
            f"After paying, you'd have {_inr(after)}, below the {_inr(minimum_balance)} "
            "minimum balance you asked to keep safe."
        )

    over_budget = [g for g in group_list if g["within_budget"] is False]
    uncapped = [g for g in group_list if g["within_budget"] is None]
    budgeted_groups = [g for g in group_list if g["budget"] is not None]
    for group in over_budget:
        budget = group["budget"]
        labels = ", ".join(group["items"])
        if budget["remaining"] < 0:
            warnings.append(
                f"Your {group['category']} budget is already over by "
                f"{_inr(abs(budget['remaining']))} this month, and {labels} costs "
                f"{_inr(group['subtotal'])} more."
            )
        else:
            warnings.append(
                f"Only {_inr(budget['remaining'])} is left in your {group['category']} budget "
                f"({_inr(budget['limit'])} limit), and {labels} needs {_inr(group['subtotal'])}."
            )
        recommendations.append(
            f"Either trim other {group['category']} spending this month, "
            "or wait until next month's budget resets."
        )
        verdict = VERDICT_CAUTION if verdict == VERDICT_AFFORDABLE else verdict
    checks["by_budget"] = (None if not budgeted_groups else not over_budget)

    if not budget_overview:
        reasons.append(
            f"No budgets are set for {month_label}, so nothing in your budget plan caps "
            "this purchase."
        )
    elif uncapped:
        cats = " or ".join(g["category"] for g in uncapped)
        items_label = ", ".join(item for group in uncapped for item in group["items"])
        many = sum(len(group["items"]) for group in uncapped) > 1
        reasons.append(
            f"No {cats} budget has been set for {month_label} ({items_label}), so "
            + ("those items aren't" if many else "it isn't")
            + " capped by your budgets"
            + (f" — the {len(other_budgets)} other category budget(s) stay independent."
               if other_budgets else ".")
        )

    if goals["remaining_total"] > 0:
        checks["by_savings_goals"] = after >= goals["remaining_total"]
        if after < goals["remaining_total"]:
            position = (f"be {_inr(-after)} in deficit" if after < 0
                        else f"have {_inr(after)} left in total")
            warnings.append(
                f"Your active goal(s) still need {_inr(goals['remaining_total'])}; after "
                f"{'these purchases' if plural else 'this purchase'} you'd {position}."
            )
            if goals["needed_per_month"]:
                warnings.append(
                    f"Staying on schedule for those goals needs about "
                    f"{_inr(goals['needed_per_month'])} per month."
                )
            if verdict == VERDICT_AFFORDABLE:
                verdict = VERDICT_CAUTION

    if surplus["sufficient_data"]:
        avg_net = surplus["avg_net"]
        checks["by_monthly_surplus"] = avg_net > 0 and total <= avg_net
        if avg_net <= 0:
            warnings.append(
                f"Across {surplus['months_used']} months you spend about {_inr(abs(avg_net))} "
                "more than you earn, so this can't be replaced from a monthly surplus."
            )
            if verdict == VERDICT_AFFORDABLE:
                verdict = VERDICT_NOT_RECOMMENDED
        elif total > avg_net:
            warnings.append(
                f"It costs more than a typical month's surplus ({_inr(avg_net)}), so it would "
                "take a while to rebuild that buffer."
            )
            if verdict == VERDICT_AFFORDABLE:
                verdict = VERDICT_CAUTION
    else:
        reasons.append(
            f"{_history_phrase(surplus['months_used'])}, so the monthly-surplus "
            "check couldn't be applied."
        )

    object_word = "them" if plural else "it"
    subject_word = "they" if plural else "it"
    if verdict == VERDICT_AFFORDABLE:
        floor_note = (f" — above your {_inr(minimum_balance)} floor" if minimum_balance else "")
        reasons.append(f"{_inr(total)} leaves you {_inr(after)}{floor_note}.")
        recommendations.append(
            f"They fit your numbers; enjoy {object_word}." if plural
            else "It fits your numbers; enjoy it."
        )
    elif verdict == VERDICT_NOT_RECOMMENDED:
        recommendations.append(
            "Wait until the money is actually in the ledger, or reduce the amount."
        )
    else:
        recommendations.append(
            f"You can technically pay for {object_word}, but the total comes straight out of "
            "your budget, goal or safety net — consider postponing or cheaper options."
        )

    outcome = (f"put you {_inr(-after)} into deficit" if after < 0
               else f"leave {_inr(after)} of your {_inr(balance)} balance")
    capped = [g for g in group_list if g["budget"] is not None]
    uncapped_named = [g for g in group_list if g["budget"] is None]
    clauses = []
    if capped:
        clauses.append(
            "Budget for " + month_label + ": " + "; ".join(
                f"{g['category']} {_inr(g['budget']['remaining'])} left of "
                f"{_inr(g['budget']['limit'])}" for g in capped
            )
        )
    if uncapped_named:
        others = ", ".join(f"{b['category']} {_inr(b['remaining'])} left"
                           for b in other_budgets[:3])
        clauses.append(
            "No " + " / ".join(g["category"] for g in uncapped_named)
            + " budget is set, so " + subject_word + " "
            + ("are" if plural else "is") + " not capped by your other budgets"
            + (f" ({others} — separate categories, unaffected)" if others else "")
        )
    if not clauses:
        clauses.append(f"No budgets are set for {month_label}")
    budget_clause = ". ".join(clauses) + "."

    if plural:
        listing = " + ".join(f"{p['description']} {_inr(p['amount'])}" for p in purchases)
        subject = f"{len(purchases)} purchases totalling {_inr(total)} ({listing})"
    else:
        subject = f"{_inr(total)} for {purchases[0]['description']}"
    message = (
        f"{VERDICT_LABELS[verdict]}: {subject} would {outcome}. {budget_clause} All figures "
        f"come from your {breakdown['transaction_count']} recorded transactions."
    )

    only_group = group_list[0] if len(group_list) == 1 else None
    result = {
        "items": purchases,
        "total": total,
        "budget_groups": group_list,
        "amount": total,
        "item": (" + ".join(p["description"] for p in purchases) if plural
                 else purchases[0]["description"]),
        "category": only_group["category"] if only_group else None,
        "verdict": verdict,
        "verdict_label": VERDICT_LABELS[verdict],
        "current_balance": balance,
        "balance_after": after,
        "minimum_balance": minimum_balance,
        "monthly_savings_target": savings_target,
        "month_key": month_key,
        "budget": only_group["budget"] if only_group else None,
        "budget_configured": ((only_group["budget"] is not None) if only_group
                              else bool(capped)),
        "other_budgets": other_budgets,
        "budget_overview": budget_overview,
        "goals": goals,
        "surplus": surplus,
        "checks": checks,
        "reasons": reasons,
        "warnings": warnings,
        "recommendations": recommendations,
        "message": message,
        "calculations": {
            "current_balance": balance,
            "purchase_items": "; ".join(f"{p['description']} = {_inr(p['amount'])} "
                                        f"[{p['category']}]" for p in purchases),
            "purchase_amount_total": total,
            "balance_after_purchase": after,
            "minimum_balance_floor": minimum_balance,
            "budget_remaining_in_matching_category": (
                ", ".join(f"{g['category']} {_inr(g['budget']['remaining'])} left" for g in capped)
                or "not set"),
            "other_category_budgets_unaffected": (
                ", ".join(f"{b['category']} {_inr(b['remaining'])} left" for b in other_budgets)
                or "none configured"),
            "avg_monthly_surplus": (round(surplus["avg_net"], 2) if surplus["sufficient_data"]
                                    else "insufficient history"),
            "savings_goals_still_needed": goals["remaining_total"],
        },
    }
    return result


def savings_capacity(profile_id, opening_balance=None):
    """Realistic monthly saving suggestion from actual monthly records."""
    stored_opening, minimum_balance, savings_target = _preference_row(profile_id)
    opening = stored_opening if opening_balance is None else float(opening_balance)
    breakdown = calc.balance_breakdown(profile_id, opening)
    balance = breakdown["balance"]
    surplus = surplus_summary(profile_id)
    goals = _goal_commitment(profile_id)
    month_key = insights.current_month_key()
    budget_overview = _budget_picture(profile_id, month_key)

    cash_above_floor = max(0.0, balance - minimum_balance)
    reasons = []
    warnings = []
    recommendations = []
    suggested = None

    if not surplus["sufficient_data"]:
        verdict = "insufficient_data"
        reasons.append(
            _history_phrase(surplus["months_used"])
            + (", and none with income" if surplus["history"] and
               not any(m["income"] > 0 for m in surplus["history"]) else "")
            + ". A savings estimate needs at least two months of real income and spending."
        )
        if goals["needed_per_month"]:
            recommendations.append(
                f"Your dated goal(s) alone need about {_inr(goals['needed_per_month'])} per month."
            )
    else:
        avg_net = surplus["avg_net"]
        months = ", ".join(surplus["month_keys"])
        reasons.append(
            f"Across {surplus['months_used']} months ({months}) you averaged "
            f"{_inr(surplus['avg_income'])} "
            f"income against {_inr(surplus['avg_expenses'])} of expenses"
            + (f" and {_inr(surplus['avg_refunds'])} back in refunds" if surplus["avg_refunds"] else "")
            + f", i.e. {_inr(avg_net)} left over per month. Transfers are excluded."
        )
        if avg_net <= 0:
            verdict = "negative_cash_flow"
            suggested = 0.0
            warnings.append(
                f"On average you spend {_inr(abs(avg_net))} more than you earn each month, "
                "so there is nothing to set aside yet."
            )
            recommendations.append(
                "Close that monthly gap first — your Insights page lists the categories "
                "driving it."
            )
        else:
            verdict = "surplus"
            suggested = float(int(avg_net // ROUND_TO) * ROUND_TO)
            if suggested > cash_above_floor:
                warnings.append(
                    f"Your average surplus is {_inr(avg_net)}, but only {_inr(cash_above_floor)} "
                    f"of your balance sits above the {_inr(minimum_balance)} floor you set, so the "
                    "first months' plan is capped at that."
                )
                suggested = float(int(cash_above_floor // ROUND_TO) * ROUND_TO)
            if suggested <= 0:
                suggested = 0.0
                warnings.append(
                    "After protecting your minimum balance there is no room to save this month."
                )
            if goals["needed_per_month"] and goals["needed_per_month"] > suggested:
                warnings.append(
                    f"Your dated savings goals need about {_inr(goals['needed_per_month'])} per "
                    f"month to stay on track — more than the {_inr(suggested)} your history supports."
                )
            if savings_target:
                if savings_target <= suggested:
                    reasons.append(
                        f"That already covers the {_inr(savings_target)} monthly savings target "
                        "you set during onboarding."
                    )
                else:
                    warnings.append(
                        f"It is short of your stated {_inr(savings_target)} monthly savings target."
                    )
            if budget_overview:
                unspent = ", ".join(
                    f"{b['category']} {_inr(b['remaining'])}" for b in budget_overview["budgets"][:3]
                )
                recommendations.append(
                    f"Unspent budget headroom this month: {unspent} (each category is separate) — "
                    "trimming those categories frees the cash to hit the savings number."
                )
            recommendations.append(
                f"Treat {_inr(suggested)} as the safe monthly amount, and revisit it as your "
                "income or spending changes."
            )

    if verdict == "insufficient_data":
        message = (
            "Not enough history for a reliable savings estimate: " + reasons[0]
        )
    elif verdict == "negative_cash_flow":
        message = (
            f"Realistically ₹0 right now — your records average {_inr(abs(surplus['avg_net']))} "
            f"short per month. Fix that gap before setting a savings target."
        )
    else:
        floor_note = (f" and your {_inr(minimum_balance)} minimum balance"
                      if minimum_balance else "")
        message = (
            f"You can realistically save {_inr(suggested or 0)} per month — that's your average "
            f"monthly surplus of {_inr(surplus['avg_net'])}, rounded down to the nearest "
            f"₹{int(ROUND_TO)}{floor_note}."
        )

    return {
        "verdict": verdict,
        "suggested_monthly": suggested,
        "balance": balance,
        "minimum_balance": minimum_balance,
        "cash_above_floor": cash_above_floor,
        "monthly_savings_target": savings_target,
        "surplus": surplus,
        "goals": goals,
        "budget_overview": budget_overview,
        "month_key": month_key,
        "reasons": reasons,
        "warnings": warnings,
        "recommendations": recommendations,
        "message": message,
        "calculations": {
            "months_used": surplus["months_used"],
            "avg_monthly_income": round(surplus["avg_income"], 2),
            "avg_monthly_expenses": round(surplus["avg_expenses"], 2),
            "avg_monthly_refunds": round(surplus["avg_refunds"], 2),
            "avg_monthly_surplus": round(surplus["avg_net"], 2),
            "suggested_monthly_saving": (suggested if suggested is not None
                                         else "not estimable from this history"),
            "balance": balance,
            "minimum_balance_floor": minimum_balance,
            "goals_needing_per_month": round(goals["needed_per_month"], 2),
        },
    }
