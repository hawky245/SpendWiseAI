"""The intent contract shared by SpendWise AI and the configured provider (Phase 3).

Every model response must be a JSON object shaped exactly like:

    {
      "intent": one of VALID_INTENTS below,
      "confidence": 0.0-1.0,
      "entities": { ... intent-specific ... },
      "reply": "short natural-language answer (may be empty)",
      "clarification_question": "question when info is missing, else null"
    }

validate_contract() normalises and checks that shape and raises
ContractValidationError otherwise, so a bad model reply can never crash the
app or smuggle unexpected keys into business logic.
"""

import datetime

from modules.ai_exceptions import ContractValidationError

VALID_INTENTS = (
    "parse_transaction",
    "get_balance",
    "analyze_spending",
    "general_conversation",
    "purchase_affordability",
    "savings_capacity",
    "financial_advice",
    "spending_analysis",
)

TRANSACTION_TYPES = ("income", "expense", "refund", "transfer")


def _as_float(value):
    if isinstance(value, bool) or value is None:
        raise ContractValidationError("confidence must be a number")
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ContractValidationError("confidence must be a number") from None


def _as_positive_number(value):
    """Coerce a model-supplied amount ("₹2,000", 2000, "2000") to a positive float.

    Returns None instead of raising: a missing/garbled amount means "ask the user",
    not "reject the reply".
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(str(value).replace(",", "").replace("₹", "").strip())
    except ValueError:
        return None
    return number if number > 0 else None


def _unwrap(value):
    """Some models echo the contract schema and wrap scalars in single-item lists."""
    if isinstance(value, list) and len(value) == 1:
        return value[0]
    return value


def validate_contract(data):
    if not isinstance(data, dict):
        raise ContractValidationError("contract must be a JSON object")
    intent = _unwrap(data.get("intent"))
    if intent not in VALID_INTENTS:
        raise ContractValidationError(f"unknown intent: {intent!r}")

    confidence = _as_float(_unwrap(data.get("confidence", -1)))
    if not 0.0 <= confidence <= 1.0:
        raise ContractValidationError("confidence must be between 0 and 1")

    entities = data.get("entities")
    if entities is None:
        entities = {}
    if not isinstance(entities, dict):
        raise ContractValidationError("entities must be an object")

    # Schema-echo drift: some models nest the real entities under the intent name
    # (or a single wrapper key). Unwrap when the inner value is clearly the payload.
    if entities:
        wrapper = intent if intent in entities and isinstance(entities[intent], dict) else None
        if wrapper is None and len(entities) == 1:
            (only,) = entities.values()
            if isinstance(only, dict):
                wrapper = next(iter(entities))
        if wrapper is not None:
            entities = entities[wrapper]

    reply = data.get("reply") or ""
    if not isinstance(reply, str):
        raise ContractValidationError("reply must be a string")

    clarification = data.get("clarification_question")
    if clarification is not None and not isinstance(clarification, str):
        raise ContractValidationError("clarification_question must be a string or null")

    if intent == "parse_transaction":
        entities = _validate_transaction_entities({k: _unwrap(v) for k, v in entities.items()})
    elif intent == "purchase_affordability":
        entities = dict(entities)
        items = _normalise_items(entities.get("items"))
        if items:
            entities["items"] = items
            entities["amount"] = sum(item["amount"] for item in items)
        else:
            entities.pop("items", None)
            entities["amount"] = _as_positive_number(entities.get("amount"))

    return {
        "intent": intent,
        "confidence": confidence,
        "entities": entities,
        "reply": reply.strip(),
        "clarification_question": (clarification or None),
    }


def _normalise_items(value):
    """[{description, amount}] when the provider listed several purchases; else []."""
    if not isinstance(value, list):
        return []
    items = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        amount = _as_positive_number(_unwrap(entry.get("amount")))
        if amount is None:
            continue
        description = entry.get("description")
        items.append({
            "description": description.strip() if isinstance(description, str)
            and description.strip() else "this purchase",
            "amount": amount,
        })
    return items


def _validate_transaction_entities(entities):
    out = dict(entities)
    tx_type = out.get("type")
    if tx_type not in TRANSACTION_TYPES:
        tx_type = None
    out["type"] = tx_type

    amount = out.get("amount")
    if amount is not None:
        if isinstance(amount, bool):
            amount = None
        else:
            try:
                amount = float(str(amount).replace(",", ""))
            except (TypeError, ValueError):
                raise ContractValidationError("transaction amount must be numeric") from None
            if amount <= 0:
                amount = None
    out["amount"] = amount

    date = out.get("date")
    if date:
        try:
            date = datetime.date.fromisoformat(str(date)[:10]).isoformat()
        except ValueError:
            date = None
    out["date"] = date or datetime.date.today().isoformat()

    for key in ("description", "category"):
        value = out.get(key)
        out[key] = value.strip() if isinstance(value, str) and value.strip() else None

    from modules.transaction_manager import PAYMENT_METHODS

    payment = out.get("payment_method")
    out["payment_method"] = payment.strip() if isinstance(payment, str) and payment.strip() in PAYMENT_METHODS else None
    return out
