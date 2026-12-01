"""Adaptive bank-statement CSV importer for SpendWise AI (Phase 4).

Real bank exports vary wildly, so nothing depends on exact column names:
columns are normalised and matched by scored aliases, and the transaction
direction is derived from whichever format the file actually uses:
A) amount + type column, B) signed amount, C) debit/credit pair,
D) Dr/Cr suffixes, E) plain positive amount (flagged for review).
Running-balance columns are never used as amounts. Dates support ISO,
DD/MM, MM/DD, DD-MM, DD Mon YYYY and timestamps, with day/month order
inferred and flagged when ambiguous. Rows carry status ok/review/invalid.
AI assistance is optional, description-only and never invents figures.
"""

import datetime
import io
import json
import re
from typing import Optional

import pandas as pd

from modules import transaction_manager as tm

_ROLE_ALIASES = {
    "balance": ["closing balance", "available balance", "running balance", "balance amount", "balance"],
    "debit": ["withdrawal amount", "debit amount", "withdrawal amt", "money out",
              "withdrawal", "withdrawl", "debit", "dr", "wd"],
    "credit": ["deposit amount", "credit amount", "money in", "deposit", "credit", "cr", "dep"],
    "amount": ["transaction amount", "txn amount", "amount inr", "amount rs",
               "rs amount", "amt", "amount"],
    "type": ["dr cr indicator", "debit credit indicator", "transaction type",
             "type", "dr cr", "d c"],
    "date": ["transaction date", "posting date", "value date", "txn date",
             "date time", "datetime", "date"],
    "description": ["transaction details", "merchant name", "narration", "particulars",
                    "remarks", "details", "merchant", "narrative", "payee", "description", "desc"],
    "category": ["expense type", "transaction category", "spend category", "category"],
    "payment_method": ["payment method", "payment mode", "tender", "channel", "mode"],
    "account": ["account no", "a/c no", "acct no", "account number", "ac no", "account"],
}

# Priority when a header could match several roles.
_ROLE_PRIORITY = ["balance", "debit", "credit", "amount", "type", "date",
                  "description", "category", "payment_method", "account"]

_DIRECTION_WORDS = {
    "dr": "debit", "debit": "debit", "withdrawal": "debit", "withdrawl": "debit",
    "wd": "debit", "money out": "debit", "paid out": "debit",
    "cr": "credit", "credit": "credit", "deposit": "credit", "dep": "credit",
    "money in": "credit", "paid in": "credit",
}

# Narration markers for money moved between the user's own accounts. These are
# Transfers (balance-neutral), not income/expense — the whole point of the
# transfer type. Detection stays conservative and always flags for review.
_TRANSFER_MARKERS = (
    "trf frm", "trf from", "trf to", "fdrl", "internal fund transfer",
    "fund transfer", "self transfer", "transfer frm", "transfer from",
    "transfer to", "tf from self",
)

# ATM cash withdrawals move money from the bank balance into cash in hand —
# that is a transfer, not spending, until the user says otherwise.
_CASH_OUT_MARKERS = ("atm", "cash withdrawal", "cash atm", "atm withdrawl")

# Deposits that clearly are not fresh income.
_REFUND_MARKERS = ("refund", "reversal", "cashback", "return credited", "order cancelled")

# Deposits with real income evidence — anything else stays income but flagged.
_INCOME_EVIDENCE = (
    "salary", "payroll", "stipend", "pocket money", "scholarship", "grant",
    "gift", "interest", "rent received", "repayment", "freelance", "refund",
    "reversal", "cashback", "from parent", "from father", "from mother",
)


def _cell_text(value) -> str:
    """Cell to clean text; pandas NaN and literal 'nan'/'none' become empty."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    text = str(value).strip()
    return "" if text.lower() in ("nan", "none", "null") else text


def _norm(value) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", str(value).lower())).strip()


def _score_alias(norm_header: str, alias: str) -> float:
    if norm_header == alias:
        return 1.0
    if norm_header.startswith(alias + " ") or norm_header.endswith(" " + alias):
        return 0.8
    if alias in norm_header.split():
        return 0.7
    if alias in norm_header:
        return 0.45
    return 0.0


def detect_columns(columns) -> dict:
    """Map each logical role to the best-matching real column name.

    Every (role, column) pair is scored; the highest score wins, role
    priority only breaks ties, and no column is ever claimed twice — so
    "TRANSACTION DETAILS" stays the description instead of losing its
    "cr" substring to the credit role, and a running-balance column is
    never mistaken for an amount.
    """
    scored = []
    for role_index, role in enumerate(_ROLE_PRIORITY):
        for col_index, col in enumerate(columns):
            norm = _norm(col)
            if not norm:
                continue
            matched = max(_score_alias(norm, alias) for alias in _ROLE_ALIASES[role])
            if matched:
                scored.append((matched, -role_index, -col_index, col, role))

    best = {}
    taken = set()
    for score, _ri, _ci, col, role in sorted(scored, reverse=True):
        if role in best or col in taken:
            continue
        best[role] = (score, col)
        taken.add(col)
    return {role: col for role, (score, col) in best.items()}


def unrecognized_columns(columns, mapping: dict) -> list:
    used = set(mapping.values())
    return [c for c in columns if c not in used]


def _required_missing(roles: dict) -> list:
    missing = []
    if "date" not in roles:
        missing.append("date")
    if "description" not in roles:
        missing.append("description")
    if not ("amount" in roles or ("debit" in roles and "credit" in roles)):
        missing.append("amount (or debit/credit pair)")
    return missing


def detect_column_mapping(columns) -> Optional[dict]:
    """Backwards-compatible wrapper: role map, or None if essentials missing."""
    roles = detect_columns(list(columns))
    return None if _required_missing(roles) else roles


_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}

_SLASH_RE = re.compile(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})")


def parse_date(date_str, dayfirst: Optional[bool] = None) -> Optional[str]:
    """Parse various date formats into ISO format (YYYY-MM-DD).

    dayfirst True/False forces DD/MM vs MM/DD order; None tries day-first
    first, then month-first, and returns whichever is a valid calendar date.
    """
    if date_str is None or (isinstance(date_str, float) and pd.isna(date_str)):
        return None
    date_str = str(date_str).strip()
    if not date_str:
        return None

    try:
        return datetime.date.fromisoformat(date_str[:10]).isoformat()
    except ValueError:
        pass

    match = re.match(r"(\d{1,2})[\s-]([a-z]{3})[a-z]*[\s-](\d{2,4})", date_str.lower())
    if match and match.group(2) in _MONTHS:
        day, month, year = int(match.group(1)), _MONTHS[match.group(2)], int(match.group(3))
        if year < 100:
            year += 2000
        try:
            return datetime.date(year, month, day).isoformat()
        except ValueError:
            return None

    match = _SLASH_RE.match(date_str)
    if match:
        a, b, y = int(match.group(1)), int(match.group(2)), int(match.group(3))
        if y < 100:
            y += 2000
        orders = (
            [(a, b)] if dayfirst is True
            else [(b, a)] if dayfirst is False
            else [(a, b), (b, a)]
        )
        for first, second in orders:
            try:
                return datetime.date(y, second, first).isoformat()
            except ValueError:
                continue
    return None


def detect_date_order(samples) -> str:
    """Return iso, named, ddmm, mmdd or ambiguous from raw column values."""
    saw_slash = False
    day_first_proof = month_first_proof = False
    for raw in samples:
        text = str(raw or "").strip()
        if not text:
            continue
        try:
            datetime.date.fromisoformat(text[:10])
            return "iso"
        except ValueError:
            pass
        if re.match(r"\d{1,2}[\s-][a-z]{3}", text.lower()):
            return "named"
        match = _SLASH_RE.match(text)
        if match:
            saw_slash = True
            a, b = int(match.group(1)), int(match.group(2))
            if a > 12:
                day_first_proof = True
            if b > 12:
                month_first_proof = True
    if not saw_slash:
        return "ambiguous"
    if day_first_proof and not month_first_proof:
        return "ddmm"
    if month_first_proof and not day_first_proof:
        return "mmdd"
    return "ambiguous"


_DRCR_RE = re.compile(r"(?:^|\s)(dr|cr|debit|credit)\.?(?:$|\s)", re.IGNORECASE)


def parse_amount(amount_str) -> tuple:
    """Return (signed_value_or_None, direction_or_None).

    direction is debit/credit when the cell declares it ("150 Dr", "50000 Cr");
    the value keeps its mathematical sign, accounting parentheses (-) included.
    """
    if amount_str is None or (isinstance(amount_str, float) and pd.isna(amount_str)):
        return None, None
    text = str(amount_str).strip()
    if not text:
        return None, None

    direction = None
    match = _DRCR_RE.search(text)
    if match:
        direction = _DIRECTION_WORDS[match.group(1).lower()]
        text = _DRCR_RE.sub(" ", text).strip()

    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1]

    text = re.sub(r"[₹$€£,\s]", "", text)
    text = re.sub(r"^(inr|rs\.?)|(inr|rs\.?)$", "", text, flags=re.IGNORECASE)
    if text.startswith("-"):
        negative = not negative
        text = text[1:]
    elif text.startswith("+"):
        text = text[1:]

    if not text:
        return None, direction
    try:
        value = float(text)
    except ValueError:
        return None, direction
    if negative:
        value = -value
    return value, direction


_CATEGORY_RULES = [
    ("Food", ["swiggy", "zomato", "eatery", "restaurant", "cafe", "coffee", "lunch",
              "dinner", "breakfast", "grocery", "supermarket", "bigbasket", "dmart",
              "food", "snack", "canteen", "biryani"]),
    ("Transportation", ["uber", "ola", "rapido", "bus", "bmtc", "metro", "train", "irctc",
                        "petrol", "diesel", "fuel", "parking", "toll", "auto", "cab",
                        "transport", "indigo", "airlines"]),
    ("Subscriptions", ["netflix", "spotify", "amazon prime", "hotstar", "youtube premium",
                       "subscription", "membership", "renewal", "iptv", "broadband",
                       "data recharge", "recharge"]),
    ("Shopping", ["amazon", "flipkart", "myntra", "ajio", "meesho", "shopping", "store",
                  "mall", "clothing", "electronics", "croma", "reliance digital",
                  "headphones", "shoes", "nike", "adidas", "puma", "bata", "woodland"]),
    ("Entertainment", ["movie", "cinema", "pvr", "inox", "gaming", "steam",
                       "concert", "entertainment", "google play", "play store",
                       "app store", "bookmyshow"]),
    ("Education", ["college", "school", "university", "tuition", "exam", "course",
                   "book", "stationery", "education", "fees"]),
    ("Accommodation", ["rent", "hostel", "pg ", "accommodation", "lease", "landlord",
                       "mess", "water bill", "electricity"]),
    ("Healthcare", ["pharmacy", "medical", "hospital", "doctor", "medicine", "clinic",
                    "health", "apollo", "practo"]),
    ("Pocket Money", ["pocket money", "allowance", "parents", "father", "mother"]),
    ("Salary", ["salary", "payroll", "wages", "stipend"]),
    ("Freelancing", ["freelance", "gig", "upwork", "fiverr", "client"]),
    ("Part-time Job", ["part time", "part-time", "parttime"]),
    ("Scholarship", ["scholarship", "grant", "fellowship"]),
    ("Gift", ["gift", "birthday", "wedding"]),
]


def infer_category(description: str, tx_type: str = "expense") -> tuple:
    """Return (category, confident). Other is returned as not confident."""
    text = (description or "").lower()
    if not text.endswith(" "):
        text += " "
    allowed = tm.categories_for(tx_type)
    for category, keywords in _CATEGORY_RULES:
        if category not in allowed:
            continue
        if any(kw in text for kw in keywords):
            return category, True
    return ("Other", False)


def sanitize_description_for_ai(description: str) -> str:
    """Strip digit runs (account numbers, refs) and cap length before AI use."""
    cleaned = re.sub(r"[a-z]*\d[\da-z\-]{4,}", "#", (description or "").lower())
    cleaned = re.sub(r"#([\s#]*)#", "#", cleaned)
    return cleaned[:60].strip()


def _detect_mode(df: pd.DataFrame, roles: dict) -> str:
    if "debit" in roles and "credit" in roles:
        return "two_column"
    if "amount" in roles:
        if "type" in roles:
            return "amount_type"
        for value, direction in df[roles["amount"]].head(50).map(parse_amount):
            if direction is not None:
                return "amount_drcr"
            if value is not None and value < 0:
                return "amount_signed"
        return "amount_positive"
    return "unknown"


def parse_csv_row(row, mapping: dict, mode: str = "auto",
                  dayfirst: Optional[bool] = None) -> dict:
    """Parse one CSV row into a transaction candidate with a status."""
    issues = []

    date = parse_date(row.get(mapping.get("date", ""), ""), dayfirst)
    if not date:
        return {"status": "invalid", "issues": ["Unrecognised date format"], "raw": dict(row)}

    if mode == "two_column":
        credit = parse_amount(row.get(mapping.get("credit", ""), ""))[0] or 0.0
        debit = parse_amount(row.get(mapping.get("debit", ""), ""))[0] or 0.0
        if credit > 0 and debit > 0:
            issues.append("Both debit and credit filled — verify direction")
        if credit > 0:
            amount, tx_type = abs(credit), "income"
        elif debit > 0:
            amount, tx_type = abs(debit), "expense"
        else:
            return {"status": "invalid", "issues": ["Row has no debit or credit amount"],
                    "raw": dict(row)}
    elif mode == "amount_type":
        value = parse_amount(row.get(mapping.get("amount", ""), ""))[0]
        direction = _DIRECTION_WORDS.get(_norm(row.get(mapping.get("type", ""), "")))
        if value is None:
            return {"status": "invalid", "issues": ["Unreadable amount"], "raw": dict(row)}
        amount = abs(value)
        if direction == "credit":
            tx_type = "income"
        elif direction == "debit":
            tx_type = "expense"
        elif value < 0:
            tx_type = "expense"
        else:
            tx_type = "income"
            issues.append("Type column unclear — defaulted to income; verify")
    elif mode in ("amount_signed", "amount_drcr"):
        value, direction = parse_amount(row.get(mapping.get("amount", ""), ""))
        if value is None:
            return {"status": "invalid", "issues": ["Unreadable amount"], "raw": dict(row)}
        if direction == "debit":
            amount, tx_type = abs(value), "expense"
        elif direction == "credit":
            amount, tx_type = abs(value), "income"
        else:
            amount, tx_type = abs(value), ("expense" if value < 0 else "income")
    else:  # amount_positive / unknown
        value, direction = parse_amount(row.get(mapping.get("amount", ""), ""))
        if value is None:
            return {"status": "invalid", "issues": ["Unreadable amount"], "raw": dict(row)}
        if direction == "debit":
            amount, tx_type = abs(value), "expense"
        elif direction == "credit":
            amount, tx_type = abs(value), "income"
        elif value < 0:
            amount, tx_type = abs(value), "expense"
        else:
            amount, tx_type = abs(value), "expense"
            issues.append("No direction info in file — assumed expense; verify")

    description = _cell_text(row.get(mapping.get("description", ""), ""))
    if not description:
        description = "Imported transaction"
        issues.append("Missing description in file")

    # Narration-based reclassification — evidence beats column position.
    desc_lower = description.lower()
    if tx_type in ("income", "expense") and any(m in desc_lower for m in _TRANSFER_MARKERS):
        tx_type = "transfer"
        issues.append("Narration looks like a transfer between your own accounts — "
                      "classified as Transfer (does not change your balance)")
    elif tx_type == "expense" and any(m in desc_lower for m in _CASH_OUT_MARKERS):
        tx_type = "transfer"
        issues.append("ATM cash withdrawal — treated as Transfer (bank → cash in hand); "
                      "edit if you actually spent it")
    elif tx_type == "income" and any(m in desc_lower for m in _REFUND_MARKERS):
        tx_type = "refund"
        issues.append("Narration mentions a refund — classified as Refund (not income)")
    elif tx_type == "income" and not any(m in desc_lower for m in _INCOME_EVIDENCE):
        issues.append("Deposit assumed to be income — verify (could be a transfer or refund)")

    category = None
    if tx_type == "transfer":
        category = "Transfer"
    elif "category" in mapping:
        raw_cat = _cell_text(row.get(mapping["category"], ""))
        if raw_cat and raw_cat in tm.categories_for(tx_type):
            category = raw_cat
    if category is None:
        category, confident = infer_category(description, tx_type)
        if not confident:
            issues.append("Category guessed as Other — edit or use AI assist")

    payment_method = "Cash"
    if "payment_method" in mapping:
        raw_pm = _cell_text(row.get(mapping["payment_method"], ""))
        if raw_pm in tm.PAYMENT_METHODS:
            payment_method = raw_pm
        elif raw_pm:
            payment_method = "Other"
            issues.append(f"Payment method [{raw_pm}] not recognised — set to Other")

    status = "review" if issues else "ok"
    return {
        "date": date,
        "description": description[:100],
        "amount": round(amount, 2),
        "type": tx_type,
        "category": category,
        "payment_method": payment_method,
        "status": status,
        "issues": issues,
        "ai_candidate": category == "Other",
    }


def analyze_csv(file_content: bytes, mapping: Optional[dict] = None,
                dayfirst: Optional[bool] = None) -> dict:
    """Full adaptive analysis of a statement file. Never writes to the database."""
    result = {
        "ok": False, "reasons": [], "columns": [], "detected": {}, "unrecognized": [],
        "mode": "unknown", "date_order": "ambiguous", "date_ambiguous": False,
        "transactions": [], "summary": {}, "accounts": [], "multi_account": False,
    }
    try:
        content = file_content.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            content = file_content.decode("latin-1")
        except UnicodeDecodeError:
            result["reasons"].append("The file is not readable text (encoding failed).")
            return result

    try:
        df = pd.read_csv(io.StringIO(content))
    except Exception as e:
        result["reasons"].append(f"Could not read the CSV structure: {e}")
        return result

    df.columns = [str(c).strip() for c in df.columns]
    result["columns"] = list(df.columns)
    if df.empty:
        result["reasons"].append("The file has headers but no data rows.")
        return result

    roles = mapping or detect_columns(df.columns)
    missing = _required_missing(roles)
    if missing:
        result["detected"] = roles
        result["reasons"].append(
            "Could not identify: " + ", ".join(missing)
            + ". Detected so far: "
            + (", ".join(f"{r} -> {c}" for r, c in roles.items()) or "nothing")
            + ". Map the columns manually below."
        )
        return result

    mode = _detect_mode(df, roles)
    if mode == "unknown":
        result["reasons"].append("Found date/description columns but no usable amount column.")
        return result

    date_order = detect_date_order(df[roles["date"]].head(60))
    if date_order == "ddmm":
        dayfirst = True
    elif date_order == "mmdd":
        dayfirst = False
    result["date_ambiguous"] = date_order == "ambiguous" and any(
        _SLASH_RE.match(str(v)) for v in df[roles["date"]].head(60)
    )

    transactions = [parse_csv_row(row, roles, mode, dayfirst) for _, row in df.iterrows()]

    # Multiple account numbers: report masked values for review; never use the
    # account column as a description or amount.
    accounts = []
    raw_accounts = set()
    if "account" in roles:
        raw_accounts = {
            str(v).strip().rstrip("'\"")
            for v in df[roles["account"]].dropna().unique()
        }
        accounts = sorted("••••" + a[-4:] if len(a) > 4 else "••••" for a in raw_accounts)
    result["accounts"] = accounts
    result["multi_account"] = len(raw_accounts) > 1

    valid = [t for t in transactions if t["status"] != "invalid"]
    if not valid:
        first_issue = transactions[0]["issues"][0] if transactions else "amounts were unreadable"
        result["reasons"].append(
            f"Columns were detected but no rows parsed. Sample error: {first_issue}."
        )

    result.update({
        "ok": bool(valid),
        "detected": roles,
        "unrecognized": unrecognized_columns(df.columns, roles),
        "mode": mode,
        "date_order": date_order,
        "transactions": transactions,
        "summary": {
            "total_rows": len(transactions),
            "ok": sum(1 for t in transactions if t["status"] == "ok"),
            "review": sum(1 for t in transactions if t["status"] == "review"),
            "invalid": sum(1 for t in transactions if t["status"] == "invalid"),
        },
    })
    return result


def parse_csv_file(file_content: bytes, mapping: Optional[dict] = None) -> list:
    """Backwards-compatible API: parsed transactions (ok + review), no status noise."""
    result = analyze_csv(file_content, mapping=mapping)
    return [
        {k: v for k, v in t.items() if k not in ("status", "issues", "ai_candidate", "raw")}
        for t in result["transactions"] if t["status"] != "invalid"
    ]


def suggest_categories(descriptions: list) -> dict:
    """AI categorisation for unknown descriptions ONLY — sanitized text, no
    amounts/dates/balances/account numbers, suggestions require user review,
    and nothing is imported. Returns an empty dict without a key or on failure."""
    unique = list({d for d in descriptions if d})[:20]
    if not unique:
        return {}
    try:
        from ai.ai_client import get_orchestrator

        orch = get_orchestrator()
    except Exception:
        return {}

    allowed = sorted(set(tm.EXPENSE_CATEGORIES) | set(tm.INCOME_CATEGORIES))
    allowed_list = ", ".join(allowed)
    system = (
        "You categorise bank-statement narration strings for a student finance app. "
        "Return JSON only: {\"categories\": {\"<sanitized description>\": \"<category> or null\"}}. "
        f"Allowed categories: {allowed_list}. "
        "If unsure, use null. Never invent information beyond the description text."
    )
    sanitized = [sanitize_description_for_ai(d) for d in unique]
    payload = json.dumps({"descriptions": sanitized})
    try:
        data = orch.generate_json(
            f"Sanitized descriptions:\n{payload}\n\nReturn the categories JSON.",
            system=system,
        )
    except Exception:
        return {}

    raw_map = data.get("categories") if isinstance(data, dict) else None
    if not isinstance(raw_map, dict):
        return {}
    allowed_set = set(allowed)
    return {
        desc: raw_map[key]
        for desc, key in zip(unique, sanitized)
        if isinstance(raw_map.get(key), str) and raw_map.get(key) in allowed_set
    }


def detect_duplicates(new_transactions: list, existing_transactions: list) -> tuple:
    """Detect potential duplicates based on date, description, amount.

    Returns:
        (duplicates, unique_new) where duplicates are transactions that match
        existing ones, and unique_new are those that don't.
    """
    duplicates = []
    unique = []

    for new_tx in new_transactions:
        is_dup = False
        for existing in existing_transactions:
            if (existing['date'] == new_tx['date'] and
                abs(existing['amount'] - new_tx['amount']) < 0.01 and
                new_tx['description'].lower() in existing['description'].lower()):
                is_dup = True
                break
        if is_dup:
            duplicates.append(new_tx)
        else:
            unique.append(new_tx)

    return duplicates, unique


def import_transactions(transactions: list, profile_id: int) -> tuple:
    """Import a list of transaction dicts into the database.

    Args:
        transactions: List of transaction dicts from parse_csv_file
        profile_id: User profile ID

    Returns:
        (saved_count, errors_list)
    """
    saved = 0
    errors = []

    for i, tx in enumerate(transactions):
        tx_id, error = tm.create(
            profile_id,
            tx['type'],
            tx['amount'],
            tx['description'],
            tx['category'],
            tx['date'],
            tx['payment_method'],
        )
        if tx_id:
            saved += 1
        else:
            errors.append(f"Transaction {i+1} ({tx['description']}): {error}")

    return saved, errors


def generate_csv_template() -> str:
    """Generate a CSV template with the expected columns."""
    return """Date,Description,Amount,Type,Category,Payment Method
2026-01-15,Lunch with friends,150,expense,Food,UPI
2026-01-16,Salary credited,50000,income,Salary,Bank Transfer
2026-01-17,Netflix subscription,649,expense,Subscriptions,Credit Card
2026-01-18,Bus fare,50,expense,Transportation,Cash
2026-01-19,Refund from Amazon,500,refund,Shopping,Credit Card
"""