"""Maps validated intent contracts onto local app actions (Phase 3, extended in Phase 7).

The provider only classifies (see ai/ai_client + modules/ai_contracts); this module
turns the classification into concrete behaviour using the existing deterministic
engines: balance_calculator, transaction_manager, the Phase 7 analysis engine and
the transactions table.

Money figures are ALWAYS computed here from SQLite — never taken from the model.
For affordability and savings-capacity answers the provider may only re-word
figures Python already produced (see modules/financial_analysis).
"""

from modules import balance_calculator as calc
from modules import financial_analysis as analysis
from modules import financial_context as fc
from modules import question_router
from modules import transaction_manager as tm
from modules.transaction_parser import parse_transactions

CONFIDENCE_THRESHOLD = 0.8


def _inr(value):
    return f"₹{value:,.2f}"


def _spending_report(profile_id, entities):
    from database import transactions

    category = entities.get("category")
    if category and category not in tm.EXPENSE_CATEGORIES:
        category = None
    rows = transactions.expense_by_category(
        profile_id, date_from=entities.get("date_from"), date_to=entities.get("date_to")
    )
    period = (
        "this period"
        if (entities.get("date_from") or entities.get("date_to"))
        else "all time"
    )
    if category:
        totals = {name: total for name, total, _ in rows}
        spent = totals.get(category, 0.0)
        return {
            "action": "spending_report",
            "message": f"You've spent {_inr(spent)} on {category} {period}.",
            "table": rows,
        }
    if not rows:
        if entities.get("date_from") or entities.get("date_to"):
            # The requested period is empty — answer with all-time data instead
            # of a dead end (common right after importing older statements).
            all_rows = transactions.expense_by_category(profile_id)
            if all_rows:
                grand_total = sum(total for _, total, _ in all_rows)
                top_category, top_total, _ = all_rows[0]
                lines = ", ".join(f"{name} {_inr(total)}" for name, total, _ in all_rows[:5])
                return {
                    "action": "spending_report",
                    "message": (
                        "No expenses fall in that period, so here is the full picture: "
                        f"across all time you spent {_inr(grand_total)}; most of it on "
                        f"{top_category} ({_inr(top_total)}). Breakdown: {lines}."
                    ),
                    "table": all_rows,
                }
        return {
            "action": "spending_report",
            "message": f"No expenses recorded {period} yet.",
            "table": [],
        }
    top_category, top_total, _ = rows[0]
    grand_total = sum(total for _, total, _ in rows)
    lines = ", ".join(f"{name} {_inr(total)}" for name, total, _ in rows[:5])
    return {
        "action": "spending_report",
        "message": (
            f"Across {period} you spent {_inr(grand_total)}; most of it on "
            f"{top_category} ({_inr(top_total)}). Breakdown: {lines}."
        ),
        "table": rows,
    }


def build_proposal(entities):
    """Normalised transaction dict ready for transaction_manager after user confirm."""
    tx_type = entities["type"]
    category = entities.get("category")
    if tx_type == "transfer":
        category = "Transfer"
    elif not category or category not in tm.categories_for(tx_type):
        category = tm.categories_for(tx_type)[0]
    payment = entities.get("payment_method")
    if payment not in tm.PAYMENT_METHODS:
        payment = "Cash"
    return {
        "type": tx_type,
        "amount": float(entities["amount"]),
        "description": entities.get("description") or tm.TypeLabels[tx_type],
        "category": category,
        "date": entities.get("date"),
        "payment_method": payment,
    }


def propose_from_deterministic_parse(items):
    """Fallback: reuse the Phase 2 parser output as proposals when the provider declines."""
    proposals = []
    for item in items:
        if item.get("status") != "ok":
            continue
        proposals.append(
            {
                "type": item["type"],
                "amount": item["amount"],
                "description": item["description"],
                "category": item["category"] or "Other",
                "date": None,
                "payment_method": item.get("payment_method") or "Cash",
            }
        )
    return proposals


def fallback_parse(text):
    return parse_transactions(text)


def _get_profile_name(profile_id: int) -> str:
    """Get profile name from profile_id."""
    from database import profiles
    summary = profiles.get_active_profile_summary()
    return summary.get("name", "there") if summary else "there"


def handle_contract(contract, profile_id, opening_balance, user_text=None):
    """Return an action dict for the chat layer.

    Pass the raw `user_text` so the deterministic router can rescue questions the
    provider filed under a generic intent — affordability and savings-capacity
    questions used to come back as all-time category dumps.

    action is one of:
    - propose_transaction | clarify | balance | spending_report | reply
    - purchase_affordability | savings_capacity | financial_advice | spending_analysis
    """
    if user_text:
        contract = question_router.route(contract, user_text)

    intent = contract["intent"]
    confidence = contract["confidence"]
    entities = contract["entities"]

    if intent == "parse_transaction":
        if confidence >= CONFIDENCE_THRESHOLD and entities.get("type") and entities.get("amount"):
            proposal = build_proposal(entities)
            return {
                "action": "propose_transaction",
                "proposal": proposal,
                "message": (
                    f"Got it — I have this as a {tm.TypeLabels[proposal['type']].lower()} "
                    f"of {_inr(proposal['amount'])} for \"{proposal['description']}\". "
                    "Confirm below and I'll save it."
                ),
            }
        question = contract.get("clarification_question") or (
            "How much was it, and was that money you spent, received, refunded or transferred?"
        )
        return {"action": "clarify", "message": question}

    if intent == "get_balance":
        breakdown = calc.balance_breakdown(profile_id, opening_balance)
        return {
            "action": "balance",
            "message": (
                f"You currently have {_inr(breakdown['balance'])} available — "
                f"opening {_inr(breakdown['opening'])}, income {_inr(breakdown['income'])}, "
                f"expenses {_inr(breakdown['expenses'])}, refunds {_inr(breakdown['refunds'])} "
                "(transfers don't change the total)."
            ),
        }

    if intent == "purchase_affordability":
        return _handle_purchase_affordability(contract, profile_id, opening_balance)

    if intent == "savings_capacity":
        return _handle_savings_capacity(contract, profile_id, opening_balance)

    if intent == "analyze_spending":
        return _spending_report(profile_id, entities)

    if intent == "financial_advice":
        return _handle_financial_advice(contract, profile_id, opening_balance)

    if intent == "spending_analysis":
        return _handle_spending_analysis(contract, profile_id, opening_balance)

    return {
        "action": "reply",
        "message": contract.get("reply")
        or "I can help you record transactions, check your balance, analyse your spending, "
        "judge whether you can afford something, or estimate what you can save.",
    }


def _narrate(kind, brief, profile_name):
    """Optional provider re-wording of a finished Python analysis.

    Returns (reply, recommendations); reply is "" when no provider is usable, so
    callers keep their deterministic wording. The model cannot change a number, a
    warning or the verdict from here — warnings stay exactly as Python derived them,
    because a paraphrased duplicate reads as a new finding.
    """
    from ai import ai_client
    from modules.ai_exceptions import AIError

    try:
        orchestrator = ai_client.get_orchestrator()
    except AIError:
        return "", []
    try:
        narration = orchestrator.narrate_analysis(kind, brief, profile_name=profile_name)
    except Exception:
        return "", []
    return narration["reply"], narration["recommendations"]


def _brief(fields):
    """Flatten a computed analysis into the figure list handed to the provider."""
    lines = []
    for key, value in fields.items():
        label = key.replace("_", " ")
        if isinstance(value, bool):
            lines.append(f"{label}: {'yes' if value else 'no'}")
        elif isinstance(value, (int, float)):
            lines.append(f"{label}: {value:,.2f}")
        elif isinstance(value, str):
            if value:
                lines.append(f"{label}: {value}")
        elif value:
            lines.append(f"{label}: " + " | ".join(str(v) for v in value))
    return "\n".join(lines)


def _merge(computed_items, extra_items):
    """Append provider suggestions that add something new (case/punctuation-insensitive)."""
    merged = list(computed_items)
    seen = {_normalise(item) for item in merged}
    for item in extra_items:
        key = _normalise(item)
        if key and key not in seen:
            merged.append(item)
            seen.add(key)
    return merged


def _normalise(text):
    return "".join(ch for ch in str(text).lower() if ch.isalnum())


def _handle_financial_advice(contract, profile_id, opening_balance):
    """Handle financial advice intent using AI with full financial context."""
    from ai import ai_client
    from modules.ai_exceptions import AIError

    profile_name = _get_profile_name(profile_id)
    entities = contract["entities"]

    try:
        orchestrator = ai_client.get_orchestrator()
    except AIError as e:
        return {
            "action": "reply",
            "message": e.user_message,
        }

    # Get full financial context
    context = fc.get_financial_context(profile_id)
    figures_text = fc.format_context_for_ai(context)

    # Get the user's specific question from the contract
    user_question = entities.get("specific_question") or contract.get("reply") or "general advice"

    try:
        advice = orchestrator.get_financial_advice(figures_text, user_question,
                                                  profile_name=profile_name)
        return {
            "action": "financial_advice",
            "message": advice["reply"],
            "recommendations": advice.get("recommendations", []),
            "warnings": advice.get("warnings", []),
            "calculations": advice.get("calculations", {}),
        }
    except AIError as e:
        return {"action": "reply", "message": e.user_message}
    except Exception:
        return {"action": "reply", "message": "I couldn't generate advice right now. Please try again."}


def _purchase_items(entities):
    """Normalised [{description, amount}] from contract entities."""
    raw_items = entities.get("items")
    items = []
    if isinstance(raw_items, list):
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            try:
                amount = float(entry["amount"])
            except (KeyError, TypeError, ValueError):
                continue
            if amount > 0:
                items.append({"description": str(entry.get("description") or "this purchase"),
                              "amount": amount})
    if items:
        return items

    try:
        amount = float(entities.get("amount"))
    except (TypeError, ValueError):
        return []
    if amount <= 0:
        return []
    return [{"description": entities.get("item_description") or "this purchase",
             "amount": amount}]


def _budget_impact(computed):
    """Per-category budget lines — never a shared pot between categories."""
    groups = computed["budget_groups"]
    capped = [g for g in groups if g["budget"] is not None]
    uncapped = [g for g in groups if g["budget"] is None]
    lines = []
    for group in capped:
        budget = group["budget"]
        lines.append(
            f"{group['category']} budget ({', '.join(group['items'])}): "
            f"{_inr(budget['spent'])} of {_inr(budget['limit'])} used, "
            f"{_inr(budget['remaining'])} left, these items need {_inr(group['subtotal'])}."
        )
    if uncapped:
        others = ", ".join(
            f"{b['category']} {_inr(b['remaining'])} left" for b in computed["other_budgets"]
        )
        lines.append(
            "No " + " / ".join(g["category"] for g in uncapped) + " budget has been set for "
            + f"{', '.join(item for g in uncapped for item in g['items'])}"
            + (" — your other budgets (" + others + ") cover different categories and are "
               "unaffected." if others else ".")
        )
    if not lines:
        lines.append(
            f"No budgets are set for {computed['month_key']}, so nothing in your budget plan "
            "constrains this purchase."
        )
    return " ".join(lines)


def _handle_purchase_affordability(contract, profile_id, opening_balance):
    """Verdict computed by modules/financial_analysis; the provider only explains it."""
    entities = contract["entities"]
    purchases = _purchase_items(entities)
    if not purchases:
        question = contract.get("clarification_question") or (
            "What would you like to buy, and how much does each item cost?"
        )
        return {"action": "clarify", "message": question}

    computed = analysis.assess_purchases(
        profile_id, purchases, opening_balance=opening_balance
    )
    goals = computed["goals"]
    budget_impact = _budget_impact(computed)

    if goals["count"]:
        savings_impact = f"Active goal(s) still need {_inr(goals['remaining_total'])}" + (
            f", about {_inr(goals['needed_per_month'])} per month to stay on schedule."
            if goals["needed_per_month"] else "."
        )
    else:
        savings_impact = "No active savings goals."

    item_lines = [f"{p['description']}: {_inr(p['amount'])} [{p['category']}]"
                  for p in computed["items"]]
    group_lines = [
        f"{g['category']} subtotal {_inr(g['subtotal'])} vs budget "
        + (f"{_inr(g['budget']['remaining'])} remaining" if g["budget"] else "not set")
        for g in computed["budget_groups"]
    ]
    reply, extra_recommendations = _narrate(
        "purchase_affordability",
        _brief({
            "verdict": computed["verdict_label"],
            "answer": computed["message"],
            "items_and_categories": " | ".join(item_lines),
            "budget_per_category": " | ".join(group_lines),
            "budget_impact": budget_impact,
            "savings_impact": savings_impact,
            **computed["calculations"],
            "reasons": computed["reasons"],
            "warnings": computed["warnings"],
        }),
        _get_profile_name(profile_id),
    )

    return {
        "action": "purchase_affordability",
        "message": reply or computed["message"],
        "verdict": computed["verdict"],
        "verdict_label": computed["verdict_label"],
        "reasons": computed["reasons"],
        "items": computed["items"],
        "budget_groups": computed["budget_groups"],
        "purchase_amount": computed["total"],
        "item_description": computed["item"],
        "current_balance": computed["current_balance"],
        "estimated_balance_after": computed["balance_after"],
        "minimum_balance": computed["minimum_balance"],
        "affordable_by_balance": computed["checks"]["by_balance"],
        "affordable_by_minimum_balance": computed["checks"]["by_minimum_balance"],
        "affordable_by_budget": computed["checks"]["by_budget"],
        "affordable_by_savings_goals": computed["checks"]["by_savings_goals"],
        "budget_impact": budget_impact,
        "savings_impact": savings_impact,
        "recommendations": _merge(computed["recommendations"], extra_recommendations),
        "warnings": computed["warnings"],
        "calculations": computed["calculations"],
        "figures_from": "python",
    }


def _handle_savings_capacity(contract, profile_id, opening_balance):
    """Monthly savings suggestion from real monthly records; the provider explains it."""
    computed = analysis.savings_capacity(profile_id, opening_balance=opening_balance)
    reply, extra_recommendations = _narrate(
        "savings_capacity",
        _brief({
            "verdict": computed["verdict"],
            "answer": computed["message"],
            "months_analysed": ", ".join(computed["surplus"]["month_keys"]) or "none",
            **computed["calculations"],
            "reasons": computed["reasons"],
            "warnings": computed["warnings"],
        }),
        _get_profile_name(profile_id),
    )

    return {
        "action": "savings_capacity",
        "message": reply or computed["message"],
        "verdict": computed["verdict"],
        "sufficient_data": computed["surplus"]["sufficient_data"],
        "suggested_monthly": computed["suggested_monthly"],
        "months_used": computed["surplus"]["months_used"],
        "month_keys": computed["surplus"]["month_keys"],
        "avg_income": computed["surplus"]["avg_income"],
        "avg_expenses": computed["surplus"]["avg_expenses"],
        "avg_net": computed["surplus"]["avg_net"],
        "balance": computed["balance"],
        "minimum_balance": computed["minimum_balance"],
        "monthly_savings_target": computed["monthly_savings_target"],
        "goals_needed_per_month": computed["goals"]["needed_per_month"],
        "reasons": computed["reasons"],
        "recommendations": _merge(computed["recommendations"], extra_recommendations),
        "warnings": computed["warnings"],
        "calculations": computed["calculations"],
        "figures_from": "python",
    }


def _handle_spending_analysis(contract, profile_id, opening_balance):
    """Handle spending analysis intent using AI with full financial context."""
    from ai import ai_client
    from modules.ai_exceptions import AIError

    profile_name = _get_profile_name(profile_id)
    entities = contract["entities"]

    focus = entities.get("focus") or "general"
    category = entities.get("category")
    period = entities.get("period") or "this_month"

    try:
        orchestrator = ai_client.get_orchestrator()
    except AIError as e:
        return {"action": "reply", "message": e.user_message}

    # Get financial context
    context = fc.get_financial_context(profile_id)
    figures_text = fc.format_context_for_ai(context)

    try:
        result = orchestrator.get_spending_analysis(
            figures_text, focus, profile_name=profile_name
        )
        return {
            "action": "spending_analysis",
            "message": result["reply"],
            "focus": focus,
            "category": category,
            "period": period,
            "confirmed_patterns": result.get("confirmed_patterns", []),
            "possible_patterns": result.get("possible_patterns", []),
            "insufficient_data": result.get("insufficient_data", []),
            "key_numbers": result.get("key_numbers", {}),
            "recommendations": result.get("recommendations", []),
        }
    except AIError as e:
        return {"action": "reply", "message": e.user_message}
    except Exception:
        return {"action": "reply", "message": "I couldn't analyze your spending right now. Please try again."}
