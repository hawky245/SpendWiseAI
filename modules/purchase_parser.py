"""Split an affordability question into (item, price) pairs (Phase 8).

"Can I buy a PlayStation which costs 50000 and a game that is 2000?" used to yield
one purchase of ₹50,000. Numbers become prices only when the wording marks them as
one, so dates, years, quantities, percentages and numbers the user merely states
about their balance never enter the total — and the first/last number is never
assumed to be the sum.

Pure text handling: no database, no provider, no Streamlit.
"""

import re

_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?"

_MONEY_TOKEN = re.compile(
    rf"(?:(?P<pre>₹\s*|rs\.?\s+|inr\s+)(?P<num_pre>{_NUMBER}))"
    rf"|(?:(?P<num_post>{_NUMBER})(?P<post>\s*(?:₹|rs\.?\b|rupees\b|inr\b)))"
    rf"|(?P<plain>{_NUMBER})",
    re.IGNORECASE,
)

# A number is a price when the words in front of it say "this much for it".
_PRICE_CUE_BEFORE = re.compile(
    r"\b(costs?(?:\s+at)?|cost|costing|price[ds]?(?:\s+of)?|worth|for|around|about|nearly|"
    r"approx(?:imately)?|under|below|over|above|less than|more than|upto|up to|@)\s*$",
    re.IGNORECASE,
)

# …and never a price when the words around it say otherwise.
_NOT_A_PRICE_AFTER = re.compile(
    r"^\s*(?:%|percent|per\s*(?:month|week|day|year|annum)|/\s*(?:month|week|day|year)|"
    r"days?|weeks?|months?|years?|hours?|mins?|minutes?|times?|items?|units?|pieces?|pairs?|"
    r"gb|tb|mb|fps|mah|inch(?:es)?|class|grade|std|people|persons?|students?|off)\b",
    re.IGNORECASE,
)

# Date/sequence context ("by 2027", "in December 2026", "year 2025").
_DATE_CONTEXT_BEFORE = re.compile(
    r"\b(in|by|until|till|since|year|dated|last|next|this|after|before|during)\s*$",
    re.IGNORECASE,
)

# A number the user reports about their own money, not about a purchase:
# "my balance is 25000", "salary of 25000". Anchored to the words right before it.
_STATED_BALANCE_BEFORE = re.compile(
    r"\b(balance|bal|salary|income|earnings?|savings?|goal|target|minimum)\b"
    r"[\s\w]{0,8}$",
    re.IGNORECASE,
)

# Words that are never part of an item name.
_ITEM_NOISE = re.compile(
    r"\b(?:can|could|would|should|may|might|i|we|you|it|this|that|which|who|whom|is|are|am|be|"
    r"being|was|were|do|does|did|buy|buying|afford|affordable|purchase|get|getting|grab|take|"
    r"consider(?:ing)?|think(?:ing)?|plan(?:ning)?|want|need|like|love|of|about|to|from|with|"
    r"without|my|our|your|the|a|an|some|any|new|old|also|plus|and|then|so|because|but|if|yet|"
    r"still|for|on|at|in|by|worth|costs?|cost|costing|price[ds]?|priced|paying|each|every|"
    r"total|altogether|together|both|either|right|now|here|there|today|tomorrow|really|just|"
    r"rs|inr|given|has|have|had|isn|aren|off|lasts?|lasting|per|month|months|week|weeks|"
    r"day|days|year|years|time|times|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"spend|spent|pay|pays|put|puts|drop|drops|shell|shells|budget|both|either)\b",
    re.IGNORECASE,
)

_MONTH_WORDS = re.compile(
    r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b",
    re.IGNORECASE,
)

_YEAR = re.compile(r"^(19|20)\d{2}$")


def _clauses(text):
    """Split into candidate item clauses without breaking thousands separators."""
    protected = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    parts = re.split(
        r"\b(?:and|plus|also|then|along with|together with|as well as)\b|;|,|\?|!|\.(\s|$)|\n",
        protected,
    )
    return [part.strip(" .,-–—:;") for part in parts if part and part.strip(" .,-–—:;")]


def _numbers(clause):
    """Every number in a clause with the evidence that decides whether it is a price."""
    found = []
    for match in _MONEY_TOKEN.finditer(clause):
        raw = match.group("num_pre") or match.group("num_post") or match.group("plain")
        start, end = match.start(), match.end()
        before, after = clause[:start], clause[end:]
        symbol = bool(match.group("pre") or match.group("post"))
        cue = bool(_PRICE_CUE_BEFORE.search(before))
        glued_to_letter = bool(re.search(r"[A-Za-z]$", before))     # PS5, s24, room3
        date_fragment = bool(re.match(r"^\s*-\s*\d", after)) or bool(re.search(r"\d\s*-\s*$", before))
        plain_value = raw.replace(",", "")
        looks_like_year = bool(_YEAR.match(plain_value))
        date_context = looks_like_year and bool(_MONTH_WORDS.search(clause))
        stated_balance = bool(_STATED_BALANCE_BEFORE.search(before)) and not (symbol or cue)
        rejected = (
            glued_to_letter
            or date_fragment
            or bool(_NOT_A_PRICE_AFTER.match(after))
            or stated_balance
            or (date_context and not (symbol or cue))
            or (bool(_DATE_CONTEXT_BEFORE.search(before)) and not (symbol or cue))
        )
        found.append({
            "value": float(plain_value),
            "start": start,
            "end": end,
            "symbol": symbol,
            "cue": cue,
            "rejected": rejected,
        })
    return found


def _item_name(clause, number):
    """Nouns left in the clause once the price and the buying chatter are removed."""
    before = clause[:number["start"]] + " " + clause[number["end"]:]
    words = _MONTH_WORDS.sub(" ", before).split()
    picked, seen = [], set()
    for word in words:
        token = word.strip("().\"'?!:;")
        if not token or not re.search(r"[A-Za-z]", token):
            continue
        if _ITEM_NOISE.fullmatch(token) or _YEAR.match(token):
            continue
        key = token.lower()
        if key in seen:
            continue
        seen.add(key)
        picked.append(token)
    return (" ".join(picked)[:60] or "Additional purchase").strip()


def parse(text):
    """[{description, amount}] for every priced item in the question.

    Sentence order is preserved. A clause contributes the numbers its wording marks
    as prices; a clause with no price cue falls back to its last plain number so
    today's single-item questions ("…a game 2000", "…worth ₹2,000") keep working.
    Returns [] when the question contains no purchase price at all.
    """
    if not text or not text.strip():
        return []

    items = []
    for clause in _clauses(text):
        numbers = [n for n in _numbers(clause) if not n["rejected"]]
        if not numbers:
            continue
        cued = [n for n in numbers if n["symbol"] or n["cue"]]
        for number in (cued or [numbers[-1]]):
            items.append({"description": _item_name(clause, number),
                          "amount": number["value"]})
    return [item for item in items if item["amount"] > 0]
