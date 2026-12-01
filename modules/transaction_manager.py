"""Validated transaction operations for SpendWise AI (Phase 2).

The UI layer calls this module — never database.transactions directly —
so category/payment/date rules live in one place and are unit-testable.
"""

import datetime

from database import transactions
from modules import balance_calculator

INCOME_CATEGORIES = [
    "Pocket Money",
    "Salary",
    "Freelancing",
    "Part-time Job",
    "Scholarship",
    "Gift",
    "Other",
]

EXPENSE_CATEGORIES = [
    "Food",
    "Transportation",
    "Shopping",
    "Entertainment",
    "Education",
    "Subscriptions",
    "Accommodation",
    "Healthcare",
    "Other",
]

TRANSFER_CATEGORIES = ["Transfer"]

CATEGORIES_BY_TYPE = {
    "income": INCOME_CATEGORIES,
    "expense": EXPENSE_CATEGORIES,
    "refund": EXPENSE_CATEGORIES,
    "transfer": TRANSFER_CATEGORIES,
}

PAYMENT_METHODS = ["Cash", "UPI", "Debit Card", "Credit Card", "Bank Transfer", "Other"]

TypeLabels = {
    "income": "Income",
    "expense": "Expense",
    "refund": "Refund",
    "transfer": "Transfer",
}


def categories_for(tx_type):
    return CATEGORIES_BY_TYPE.get(tx_type, [])


def validate(profile_id, tx_type, amount, description, category, date,
             payment_method, linked_expense_id=None):
    """Return an error message, or None when the transaction is valid."""
    if tx_type not in transactions.TransactionTypes:
        return "Unknown transaction type."
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        return "Amount must be a number."
    if amount <= 0:
        return "Amount must be positive — the transaction type carries the direction."
    if not str(description or "").strip():
        return "A short description is required."
    if category not in CATEGORIES_BY_TYPE[tx_type]:
        return f"'{category}' is not a valid category for a {tx_type}."
    try:
        if isinstance(date, str):
            datetime.date.fromisoformat(date)
        elif isinstance(date, datetime.datetime):
            date = date.date()
        elif not isinstance(date, datetime.date):
            raise ValueError
    except ValueError:
        return "Date must be a valid calendar date."
    if payment_method not in PAYMENT_METHODS:
        return f"'{payment_method}' is not a supported payment method."
    if linked_expense_id is not None:
        if tx_type != "refund":
            return "Only refunds can be linked to an earlier expense."
        linked = transactions.get_transaction(linked_expense_id, profile_id)
        if linked is None:
            return "The expense you linked is not in your transaction history."
        if linked["type"] != "expense":
            return "Refunds can only be linked to an expense transaction."
    return None


def create(profile_id, tx_type, amount, description, category, date, payment_method,
           notes=None, linked_expense_id=None):
    """Validate then insert. Returns (tx_id, error_message)."""
    error = validate(profile_id, tx_type, amount, description, category, date,
                     payment_method, linked_expense_id)
    if error:
        return None, error
    if isinstance(date, (datetime.date, datetime.datetime)):
        date = date.isoformat()[:10]
    tx_id = transactions.add_transaction(
        profile_id, tx_type, float(amount), str(description).strip(), category,
        date, payment_method, (str(notes).strip() or None) if notes else None,
        linked_expense_id,
    )
    if tx_id is None:
        return None, "Database error while saving the transaction."
    return tx_id, None


def update(tx_id, profile_id, tx_type, amount, description, category, date,
           payment_method, notes=None, linked_expense_id=None):
    error = validate(profile_id, tx_type, amount, description, category, date,
                     payment_method, linked_expense_id)
    if error:
        return False, error
    if isinstance(date, (datetime.date, datetime.datetime)):
        date = date.isoformat()[:10]
    ok = transactions.update_transaction(
        tx_id, profile_id, tx_type, float(amount), str(description).strip(), category,
        date, payment_method, (str(notes).strip() or None) if notes else None,
        linked_expense_id,
    )
    return ok, (None if ok else "Transaction not found or database error.")


def delete(tx_id, profile_id):
    ok = transactions.delete_transaction(tx_id, profile_id)
    return ok, (None if ok else "Transaction not found or database error.")


def list_for_profile(profile_id, **filters):
    return transactions.list_transactions(profile_id, **filters)


def balance_after(profile_id, opening_balance):
    """Recalculated balance; callers warn (never block) when it goes negative."""
    breakdown = balance_calculator.balance_breakdown(profile_id, opening_balance)
    return breakdown["balance"], breakdown
