"""Budget management for SpendWise AI (Phase 6).

Business logic only — no Streamlit imports so it's unit-testable.
"""

import datetime
from database import transactions as db_txns


def profile_exists(profile_id: int) -> bool:
    """True when the id still references a real student_profile row.

    Guards writes so a stale id gets a clear message instead of a raw
    FOREIGN KEY constraint failure from SQLite.
    """
    conn = db_txns.create_connection()
    if conn is None:
        return False
    try:
        row = conn.execute(
            "SELECT 1 FROM student_profile WHERE id = ?", (profile_id,)
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def _month_key(date_str: str) -> str:
    """Convert ISO date to YYYY-MM key."""
    try:
        return date_str[:7]
    except Exception:
        return ""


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


def validate_budget(profile_id: int, category: str, limit_amount: float,
                    start_month: str, budget_id: int = None) -> str | None:
    """Validate a budget. Returns error message or None."""
    from modules.transaction_manager import EXPENSE_CATEGORIES

    if not category:
        return "Category is required."
    if category not in EXPENSE_CATEGORIES:
        return f"'{category}' is not a valid expense category."
    try:
        limit_amount = float(limit_amount)
    except (TypeError, ValueError):
        return "Budget limit must be a number."
    if limit_amount <= 0:
        return "Budget limit must be positive."
    try:
        year, month = map(int, start_month.split("-"))
        if month < 1 or month > 12:
            return "Invalid month."
    except Exception:
        return "Start month must be in YYYY-MM format."

    # Check for duplicate budget for same category and month
    conn = db_txns.create_connection()
    if conn:
        try:
            query = "SELECT id FROM budgets WHERE profile_id=? AND category=? AND start_month=?"
            params = [profile_id, category, start_month]
            if budget_id is not None:
                query += " AND id != ?"
                params.append(budget_id)
            row = conn.execute(query, params).fetchone()
            if row:
                return f"A budget for {category} in {start_month} already exists."
        except Exception:
            pass
        finally:
            conn.close()

    return None


def create_budget(profile_id: int, name: str, category: str, limit_amount: float,
                  start_month: str, description: str = None) -> tuple:
    """Create a new budget. Returns (budget_id, error_message)."""
    if not profile_exists(profile_id):
        return None, "No profile is linked to this session — complete onboarding first."
    error = validate_budget(profile_id, category, limit_amount, start_month)
    if error:
        return None, error

    if not name or not name.strip():
        name = f"{category} Budget"

    conn = db_txns.create_connection()
    if conn is None:
        return None, "Database connection failed."
    try:
        with conn:
            cur = conn.execute(
                """
                INSERT INTO budgets (profile_id, name, category, limit_amount, start_month, description)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (profile_id, name.strip(), category, limit_amount, start_month, description),
            )
            return cur.lastrowid, None
    except Exception as e:
        return None, f"Database error: {e}"
    finally:
        conn.close()


def update_budget(budget_id: int, profile_id: int, name: str, category: str,
                  limit_amount: float, start_month: str, description: str = None) -> tuple:
    """Update an existing budget. Returns (success, error_message)."""
    if not profile_exists(profile_id):
        return False, "No profile is linked to this session — complete onboarding first."
    error = validate_budget(profile_id, category, limit_amount, start_month, budget_id)
    if error:
        return False, error

    if not name or not name.strip():
        name = f"{category} Budget"

    conn = db_txns.create_connection()
    if conn is None:
        return False, "Database connection failed."
    try:
        with conn:
            cur = conn.execute(
                """
                UPDATE budgets
                SET name=?, category=?, limit_amount=?, start_month=?, description=?, updated_at=datetime('now')
                WHERE id=? AND profile_id=?
                """,
                (name.strip(), category, limit_amount, start_month, description, budget_id, profile_id),
            )
            return cur.rowcount == 1, None
    except Exception as e:
        return False, f"Database error: {e}"
    finally:
        conn.close()


def delete_budget(budget_id: int, profile_id: int) -> tuple:
    """Delete a budget. Returns (success, error_message)."""
    conn = db_txns.create_connection()
    if conn is None:
        return False, "Database connection failed."
    try:
        with conn:
            cur = conn.execute(
                "DELETE FROM budgets WHERE id=? AND profile_id=?",
                (budget_id, profile_id),
            )
            return cur.rowcount == 1, None
    except Exception as e:
        return False, f"Database error: {e}"
    finally:
        conn.close()


def get_budget(budget_id: int, profile_id: int) -> dict | None:
    """Get a single budget by ID."""
    conn = db_txns.create_connection()
    if conn is None:
        return None
    try:
        conn.row_factory = _row_dict
        row = conn.execute(
            "SELECT * FROM budgets WHERE id=? AND profile_id=?",
            (budget_id, profile_id),
        ).fetchone()
        return dict(row) if row else None
    except Exception:
        return None
    finally:
        conn.close()


def list_budgets(profile_id: int, start_month: str = None) -> list:
    """List budgets for a profile, optionally filtered by start_month."""
    conn = db_txns.create_connection()
    if conn is None:
        return []
    try:
        conn.row_factory = _row_dict
        query = "SELECT * FROM budgets WHERE profile_id=?"
        params = [profile_id]
        if start_month:
            query += " AND start_month=?"
            params.append(start_month)
        query += " ORDER BY start_month DESC, category"
        return [dict(r) for r in conn.execute(query, params)]
    except Exception:
        return []
    finally:
        conn.close()


def _row_dict(cursor, row):
    return {d[0]: row[i] for i, d in enumerate(cursor.description)}


def calculate_budget_spending(profile_id: int, category: str, month_key: str) -> float:
    """Calculate total expenses for a category in a given month."""
    start_date, end_date = _month_range_from_key(month_key)
    if not start_date:
        return 0.0

    # Get expenses for this category in this month
    expenses = db_txns.expense_by_category(profile_id, start_date, end_date)
    for cat, total, count in expenses:
        if cat == category:
            return total
    return 0.0


def get_budget_status(profile_id: int, budget: dict) -> dict:
    """Get comprehensive budget status including spending, remaining, percentage, alerts."""
    month_key = budget["start_month"]
    limit = budget["limit_amount"]
    category = budget["category"]

    spent = calculate_budget_spending(profile_id, category, month_key)
    remaining = limit - spent
    percentage = (spent / limit * 100) if limit > 0 else 0

    # Determine alert level
    alert = None
    if percentage >= 100:
        alert = "exceeded"
    elif percentage >= 90:
        alert = "critical"
    elif percentage >= 75:
        alert = "warning"

    return {
        "budget_id": budget["id"],
        "name": budget["name"],
        "category": category,
        "limit": limit,
        "spent": spent,
        "remaining": remaining,
        "percentage": round(percentage, 1),
        "alert": alert,
        "month_key": month_key,
        "description": budget.get("description"),
    }


def get_all_budget_statuses(profile_id: int, month_key: str = None) -> list:
    """Get status for all budgets in a given month (or all months if None)."""
    budgets = list_budgets(profile_id, month_key)
    return [get_budget_status(profile_id, b) for b in budgets]


def get_budget_overview(profile_id: int, month_key: str = None) -> dict:
    """Get aggregate budget overview for a month."""
    if month_key is None:
        today = datetime.date.today()
        month_key = today.strftime("%Y-%m")

    budgets = list_budgets(profile_id, month_key)
    statuses = [get_budget_status(profile_id, b) for b in budgets]

    total_limit = sum(s["limit"] for s in statuses)
    total_spent = sum(s["spent"] for s in statuses)
    total_remaining = sum(s["remaining"] for s in statuses)
    exceeded_count = sum(1 for s in statuses if s["alert"] == "exceeded")
    warning_count = sum(1 for s in statuses if s["alert"] == "warning")
    critical_count = sum(1 for s in statuses if s["alert"] == "critical")

    return {
        "month_key": month_key,
        "total_budget": total_limit,
        "total_spent": total_spent,
        "total_remaining": total_remaining,
        "total_percentage": round((total_spent / total_limit * 100) if total_limit > 0 else 0, 1),
        "exceeded_count": exceeded_count,
        "warning_count": warning_count,
        "critical_count": critical_count,
        "budget_count": len(statuses),
        "budgets": statuses,
    }


def get_available_budget_months(profile_id: int) -> list:
    """Get list of months that have budgets, sorted newest first."""
    conn = db_txns.create_connection()
    if conn is None:
        return []
    try:
        rows = conn.execute(
            "SELECT DISTINCT start_month FROM budgets WHERE profile_id=? ORDER BY start_month DESC",
            (profile_id,),
        ).fetchall()
        return [r[0] for r in rows]
    except Exception:
        return []
    finally:
        conn.close()


def inr(value: float) -> str:
    """Format as Indian Rupees."""
    return f"₹{value:,.2f}"