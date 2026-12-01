"""Deterministic natural-language transaction parsing for quick entry (Phase 2).

Regex + keyword rules only — no AI, no provider. The parse_transactions()
contract is what the UI depends on.

One message may contain several transactions ("got 2000 from parents, spent
200 on lunch and 100 on petrol") — each becomes an item dict:
    {"status": "ok" | "ambiguous", "type", "amount", "description",
     "category", "payment_method"}
An item is "ambiguous" when it has an amount but no detectable transaction
type; the caller must have the user resolve it. Never guesses an amount or
type, and never saves anything.
"""

import re

from modules.transaction_manager import EXPENSE_CATEGORIES, INCOME_CATEGORIES

_AMOUNT = (
    r"(?:₹|rs\.?|inr\s*)?\s*"
    r"(\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)"
    r"(?:\s*(?:₹|rs\.?))?"
)

_VERBS = {
    "income": [
        r"\breceived?\b", r"\bgot\b", r"\bearned\b", r"\bcame\s+in\b",
        r"\bcredited\b", r"\bdeposit(?:ed|s)?\s+into\b",
    ],
    "expense": [
        r"\bspent\b", r"\bpaid\b", r"\bbought\b", r"\bused\b",
        r"\bdebit(?:ed)?\b", r"\bpurchase(?:d)?\b",
    ],
    "refund": [r"\brefund(?:ed|s)?\b", r"\bmoney\s+back\b", r"\bcashback\b"],
    "transfer": [
        r"\btransfer(?:red|s)?\b", r"\bmoved?\b", r"\bshifted\b",
        r"\bto\s+my\s+(?:own|savings|bank|account)\b",
    ],
}

_CATEGORY_KEYWORDS = [
    # (regex on the whole sentence, category) — checked in order
    (r"\b(lunch|dinner|breakfast|food|snack|tea|coffee|canteen|cafe|restaurant|zomato|swiggy|maggi)\b", "Food"),
    (r"\b(grocer\w*|vegetables?|fruits?|milk|ration)\b", "Food"),
    (r"\b(bus|metro|auto|rickshaw|cab|uber|ola|fuel|petrol|diesel|train|ticket)\b", "Transportation"),
    (r"\b(clothes?|shoes?|shopping|kurta|jeans|headphones?|nike|adidas|puma)\b", "Shopping"),
    (r"\b(movie|movies|cinema|netflix|prime|game|gaming|spotify|concert|entertainment|google play|play store)\b", "Entertainment"),
    (r"\b(book|books|course|courses|tuition|college|fees?|stationery|notebook|pdf notes)\b", "Education"),
    (r"\b(subscription|subscriptions|renewal|membership)\b", "Subscriptions"),
    (r"\b(rent|hostel| accommodation|mess|pg\b|deposit)\b", "Accommodation"),
    (r"\b(medicine|medicines|doctor|hospital|pharmacy|health|clinic)\b", "Healthcare"),
    (r"\b(internet|wifi|data|recharge|mobile|broadband|electricity|bill)\b", "Subscriptions"),
    (r"\b(pocket money|parents?\b|mum|mom|dad|father|mother)\b", "Pocket Money"),
    (r"\b(salary|stipend|paycheck|pay\s*check)\b", "Salary"),
    (r"\b(freelanc\w*|client|gig)\b", "Freelancing"),
    (r"\b(part[- ]?time|job)\b", "Part-time Job"),
    (r"\b(scholarship)\b", "Scholarship"),
    (r"\b(gift|birthday|present)\b", "Gift"),
]

_PAYMENT_KEYWORDS = [
    (r"\b(upi|gpay|phonepe|paytm|bhim)\b", "UPI"),
    (r"\bcash\b", "Cash"),
    (r"\b(debit card|debit)\b", "Debit Card"),
    (r"\b(credit card|credit card:|cc)\b", "Credit Card"),
    (r"\b(bank transfer|neft|imps|ifsc)\b", "Bank Transfer"),
]

_STOPWORDS = re.compile(
    r"\b(i|me|for|on|of|to|in|at|worth|using|by|via|with|through|the|a|an|got|just|all|done|some|today|yesterday)\b",
    re.IGNORECASE,
)

# Payment phrases ("(all done) through UPI") belong to the payment method, not the description.
_PAYMENT_PHRASE = re.compile(
    r"\b(?:all\s+)?(?:done\s+)?(?:paid\s+)?(?:through|via|by|using|with)\s+(?:the\s+)?"
    r"(upi|gpay|phonepe|paytm|bhim|cash|debit\s+card|credit\s+card|bank\s+transfer|neft|imps)\b",
    re.IGNORECASE,
)


def _detect_type(text):
    """Return (type, matched) or (None, None). Refund wins over income/expense."""
    lowered = text.lower()
    for tx_type in ("refund", "transfer", "income", "expense"):
        for pattern in _VERBS[tx_type]:
            if re.search(pattern, lowered):
                return tx_type, pattern
    return None, None


def extract_amount(text):
    """First monetary number in free text, or None (public helper for routers)."""
    return _extract_amount(text)


def classify_expense_category(text):
    """Best expense category for a phrase; 'Other' when nothing matches."""
    return _extract_category(text, "expense")


def _extract_amount(text):
    match = re.search(_AMOUNT, text.lower())
    if not match:
        return None
    return float(match.group(1).replace(",", ""))


def _extract_category(text, tx_type):
    lowered = text.lower()
    allowed = INCOME_CATEGORIES if tx_type == "income" else EXPENSE_CATEGORIES
    for pattern, category in _CATEGORY_KEYWORDS:
        if category in allowed and re.search(pattern, lowered):
            return category
    return "Other"


def _extract_payment_method(text):
    lowered = text.lower()
    for pattern, method in _PAYMENT_KEYWORDS:
        if re.search(pattern, lowered):
            return method
    return None


def _extract_description(text, tx_type):
    # Strip the amount, payment phrases and verb phrase ("I spent", "Received").
    cleaned = re.sub(r"(?:₹|rs\.?|inr\s*)?\s*\d+(?:[.,]\d{1,2})?\s*(?:₹|rs\.?)?", " ", text.lower())
    cleaned = _PAYMENT_PHRASE.sub(" ", cleaned)
    cleaned = re.sub(r"\b(i|received?|got|spent|paid|bought|earned|refund(?:ed|s)?|transfer(?:red)?|moved?|used|purchase(?:d)?|came in|worth|credit(?:ed)?|money back|cashback)\b", " ", cleaned)
    cleaned = _STOPWORDS.sub(" ", cleaned)
    # Any leftover bare payment keywords; the method is stored separately.
    for pattern, _ in _PAYMENT_KEYWORDS:
        cleaned = re.sub(pattern, " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .,!-")
    if not cleaned:
        cleaned = {"income": "Income", "expense": "Expense", "refund": "Refund", "transfer": "Transfer"}[tx_type]
    cleaned = cleaned[:120]
    return cleaned[:1].upper() + cleaned[1:]


_GENERIC_HELP = (
    "I couldn't find any transaction amounts there. Try something like "
    "\"I got 2000 from parents, spent 200 on lunch and 100 on petrol\"."
)


def _raw_category(clause):
    lowered = clause.lower()
    for pattern, category in _CATEGORY_KEYWORDS:
        if re.search(pattern, lowered):
            return category
    return None


def _parse_clause(clause, inherited_type):
    """Parse one clause. Returns (item, had_amount)."""
    amount = _extract_amount(clause)
    if amount is None:
        return None, False
    tx_type, _ = _detect_type(clause)
    if tx_type is None:
        # No verb: let strong category evidence decide, else inherit, else flag.
        raw = _raw_category(clause)
        if raw and raw != "Other" and raw in INCOME_CATEGORIES:
            tx_type = "income"
        elif raw and raw in EXPENSE_CATEGORIES:
            tx_type = "expense"
        else:
            tx_type = inherited_type
    if tx_type is None:
        # An amount we can't classify: flag this item, never invent a type.
        return {
            "status": "ambiguous",
            "type": None,
            "amount": amount,
            "description": _extract_description(clause, "expense"),
            "category": None,
            "payment_method": _extract_payment_method(clause),
        }, True
    category = "Transfer" if tx_type == "transfer" else _extract_category(clause, tx_type)
    return {
        "status": "ok",
        "type": tx_type,
        "amount": amount,
        "description": _extract_description(clause, tx_type),
        "category": category,
        "payment_method": _extract_payment_method(clause),
    }, True


def parse_transactions(text):
    """Parse one message into one or more candidate transactions.

    Returns {"items": [...], "question": str | None}. A verbless amount clause
    inherits the most recent explicit type ("... spent 200 on lunch and 100 on
    petrol"); an amount with no type anywhere nearby becomes an "ambiguous"
    item the user must fix in the confirmation UI. Nothing is ever saved here.
    """
    if not text or not text.strip():
        return {"items": [], "question": _GENERIC_HELP}

    # Protect thousands separators ("2,000") from the comma split below.
    cleaned = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    clauses = [
        c.strip(" .,!;")
        for c in re.split(r"\b(?:and|plus|also|then)\b|;|,|\.(?=\s|$)|\n", cleaned)
    ]
    clauses = [c for c in clauses if c]

    items = []
    inherited_type = None
    # A payment method mentioned anywhere (e.g. a trailing "all done through UPI")
    # applies to every transaction that doesn't name its own method.
    message_payment = _extract_payment_method(cleaned)
    for clause in clauses:
        item, had_amount = _parse_clause(clause, inherited_type)
        if had_amount:
            if item["type"] is not None:
                inherited_type = item["type"]
            if item["payment_method"] is None:
                item["payment_method"] = message_payment
            items.append(item)

    if not items:
        return {"items": [], "question": _GENERIC_HELP}
    return {"items": items, "question": None}
