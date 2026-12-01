"""Deterministic question routing for the AI assistant (Phase 7 bugfix).

Small models routinely file "Can I afford X?" under analyze_spending and "How much
can I save?" under generic advice, which used to answer both with an all-time
category dump. This module recognises those two question families from the user's
own words and steers them to the dedicated handlers; the provider's classification
is only trusted when it doesn't contradict an explicit pattern.

Rule of thumb: a deterministic pattern wins over a model guess, and every price is
re-read from the user's own words — including several items in one question, which
modules.purchase_parser pairs up so the total is the sum, never the first number.
"""

import re

from modules.purchase_parser import parse as parse_purchases
from modules.transaction_parser import extract_amount

AFFORDABILITY = "purchase_affordability"
SAVINGS_CAPACITY = "savings_capacity"

_AFFORDABILITY_RE = re.compile(
    r"""(
        (?:can|could|would|should|dare)\s+(?:i|we)\s+(?:afford|spend|put\s+up|shell\s+out)
      | (?:can|could|should)\s+i\s+buy
      | (?:is|are)\s+it\s+safe\s+to\s+(?:buy|make|purchase|spend)
      | (?:worth\s+(?:the\s+)?(?:buy|purchase)|worth\s+buying|worth\s+spending)
      | \bafford(?:ing|able)?\b
    )""",
    re.VERBOSE | re.IGNORECASE,
)

_SAVINGS_RE = re.compile(
    r"""(
        how\s+much\s+(?:can|should|could|do\s+i|am\s+i)\s+(?:i\s+)?(?:realistically\s+|actually\s+|safely\s+)?
            (?:save|put\s+aside|set\s+aside|sock\s+away)
      | how\s+much\s+(?:of\s+)?(?:my\s+)?(?:income|salary|money|earnings)\s+(?:can|should)\s+i\s+save
      | (?:what|how)\s+(?:much|amount)\s+.*\b(?:savings|save)\s+(?:capacity|potential|margin)
      | (?:realistic|affordable)\s+(?:monthly\s+)?savings?(?:\s+amount|\s+capacity|\s+potential)?
      | am\s+i\s+saving\s+enough
      | (?:can|should)\s+i\s+save
      | how\s+much\s+should\s+i\s+(?:put|set)\s+aside
      | (?:savings?|save)\s+(?:every|per|a|each)\s+(?:month|week)
    )""",
    re.VERBOSE | re.IGNORECASE,
)

# Intents the router may correct. parse_transaction / get_balance are never touched:
# a recorded expense or a balance check must not be reinterpreted as advice.
_OVERRIDABLE_INTENTS = frozenset({
    "analyze_spending",
    "spending_analysis",
    "financial_advice",
    "general_conversation",
})

_ITEM_FILLER_RE = re.compile(
    r"""\b(?:can|could|would|should|dare|i|we|it|is|are|to|the|a|an|my|me|for|of|this|that|
        |buy|purchase|make|spend|spending|afford|affordable|safe|really|just|now|today|
        |worth|new|some|about|on|put|up|out|shell|so|and|yes|maybe|thinking|considering)\b""",
    re.VERBOSE | re.IGNORECASE,
)


def detect(user_text):
    """(intent, entities) for an affordability/savings question, else (None, {})."""
    text = (user_text or "").strip()
    if not text:
        return None, {}

    if _SAVINGS_RE.search(text):
        return SAVINGS_CAPACITY, {}
    if _AFFORDABILITY_RE.search(text):
        items = parse_purchases(text)
        if not items:
            amount = extract_amount(text)
            items = [{"description": _item_description(text), "amount": float(amount)}] \
                if amount else []
        total = sum(item["amount"] for item in items)
        entities = {"items": items, "amount": total or None}
        if items:
            entities["item_description"] = " + ".join(item["description"] for item in items)
        return AFFORDABILITY, entities
    return None, {}


def _item_description(text):
    """What the user wants to buy: the question minus the amount and filler words."""
    without_amount = re.sub(r"(?:₹|rs\.?|inr\s*)?\d[\d,.]*", " ", text, flags=re.IGNORECASE)
    words = [w for w in _ITEM_FILLER_RE.split(without_amount.lower()) if w.strip()]
    item = " ".join(w.strip(" ?.,!") for w in words if w.strip(" ?.,!"))
    item = re.sub(r"\s+", " ", item).strip()
    return item[:60] or None


def route(contract, user_text):
    """Return the contract to act on, corrected by deterministic patterns.

    Adds `routed_by` ("model" or "deterministic") so callers and tests can see
    who decided.
    """
    intent, entities = detect(user_text)
    routed = dict(contract)
    routed["entities"] = dict(contract.get("entities") or {})
    routed["routed_by"] = "model"

    if intent is None:
        if contract.get("intent") == AFFORDABILITY:
            routed["entities"] = _model_amount(contract, user_text)
        return routed

    if contract.get("intent") not in _OVERRIDABLE_INTENTS and contract.get("intent") != intent:
        return routed  # the model picked a protected intent — leave it alone

    routed["intent"] = intent
    routed["confidence"] = max(float(contract.get("confidence") or 0.0), 0.95)
    routed["entities"].update(entities)
    routed["routed_by"] = "deterministic"
    return routed


def _model_amount(contract, user_text):
    """Keep the model's affordability entities, but re-read prices from the text."""
    entities = dict(contract.get("entities") or {})
    items = parse_purchases(user_text or "")
    if items:
        entities["items"] = items
        entities["amount"] = sum(item["amount"] for item in items)
        entities["item_description"] = " + ".join(item["description"] for item in items)
        return {**contract, "entities": entities}

    text_amount = extract_amount(user_text or "")
    if text_amount:
        entities["amount"] = float(text_amount)
    else:
        model_amount = entities.get("amount")
        try:
            entities["amount"] = float(str(model_amount).replace(",", "").replace("₹", ""))
        except (TypeError, ValueError):
            entities.pop("amount", None)
    out = dict(contract)
    out["entities"] = entities
    return out
