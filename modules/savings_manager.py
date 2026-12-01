"""Savings goals management for SpendWise AI (Phase 6).

Business logic only — no Streamlit imports so it's unit-testable.
Contributions are internal allocations only — they do NOT create income/expense
transactions or modify the actual account balance.
"""

import datetime
from database import transactions as db_txns
from modules.budget_manager import profile_exists


def _row_dict(cursor, row):
    return {d[0]: row[i] for i, d in enumerate(cursor.description)}


def validate_goal(profile_id: int, name: str, target_amount: float,
                  target_date: str = None, goal_id: int = None) -> str | None:
    """Validate a savings goal. Returns error message or None."""
    if not name or not name.strip():
        return "Goal name is required."
    try:
        target_amount = float(target_amount)
    except (TypeError, ValueError):
        return "Target amount must be a number."
    if target_amount <= 0:
        return "Target amount must be positive."
    if target_date:
        try:
            datetime.date.fromisoformat(target_date)
        except Exception:
            return "Target date must be in YYYY-MM-DD format."
    return None


def create_goal(profile_id: int, name: str, target_amount: float,
                target_date: str = None, description: str = None) -> tuple:
    """Create a new savings goal. Returns (goal_id, error_message)."""
    if not profile_exists(profile_id):
        return None, "No profile is linked to this session — complete onboarding first."
    error = validate_goal(profile_id, name, target_amount, target_date)
    if error:
        return None, error

    conn = db_txns.create_connection()
    if conn is None:
        return None, "Database connection failed."
    try:
        with conn:
            cur = conn.execute(
                """
                INSERT INTO savings_goals (profile_id, name, target_amount, target_date, description)
                VALUES (?, ?, ?, ?, ?)
                """,
                (profile_id, name.strip(), target_amount, target_date, description),
            )
            return cur.lastrowid, None
    except Exception as e:
        return None, f"Database error: {e}"
    finally:
        conn.close()


def update_goal(goal_id: int, profile_id: int, name: str, target_amount: float,
                target_date: str = None, description: str = None,
                status: str = None) -> tuple:
    """Update an existing savings goal. Returns (success, error_message)."""
    if not profile_exists(profile_id):
        return False, "No profile is linked to this session — complete onboarding first."
    error = validate_goal(profile_id, name, target_amount, target_date, goal_id)
    if error:
        return False, error

    if status and status not in ("active", "completed"):
        return False, "Status must be 'active' or 'completed'."

    conn = db_txns.create_connection()
    if conn is None:
        return False, "Database connection failed."
    try:
        with conn:
            if status is not None:
                cur = conn.execute(
                    """
                    UPDATE savings_goals
                    SET name=?, target_amount=?, target_date=?, description=?, status=?, updated_at=datetime('now')
                    WHERE id=? AND profile_id=?
                    """,
                    (name.strip(), target_amount, target_date, description, status, goal_id, profile_id),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE savings_goals
                    SET name=?, target_amount=?, target_date=?, description=?, updated_at=datetime('now')
                    WHERE id=? AND profile_id=?
                    """,
                    (name.strip(), target_amount, target_date, description, goal_id, profile_id),
                )
            return cur.rowcount == 1, None
    except Exception as e:
        return False, f"Database error: {e}"
    finally:
        conn.close()


def delete_goal(goal_id: int, profile_id: int) -> tuple:
    """Delete a savings goal and its contributions. Returns (success, error_message)."""
    conn = db_txns.create_connection()
    if conn is None:
        return False, "Database connection failed."
    try:
        with conn:
            conn.execute(
                """
                DELETE FROM savings_contributions
                WHERE goal_id IN (SELECT id FROM savings_goals WHERE profile_id = ?)
                """,
                (profile_id,),
            )
            cur = conn.execute(
                "DELETE FROM savings_goals WHERE id=? AND profile_id=?",
                (goal_id, profile_id),
            )
            return cur.rowcount == 1, None
    except Exception as e:
        return False, f"Database error: {e}"
    finally:
        conn.close()


def get_goal(goal_id: int, profile_id: int) -> dict | None:
    """Get a single savings goal by ID with its contributions."""
    conn = db_txns.create_connection()
    if conn is None:
        return None
    try:
        conn.row_factory = _row_dict
        row = conn.execute(
            "SELECT * FROM savings_goals WHERE id=? AND profile_id=?",
            (goal_id, profile_id),
        ).fetchone()
        if not row:
            return None
        goal = dict(row)
        # Get contributions
        contribs = conn.execute(
            "SELECT * FROM savings_contributions WHERE goal_id=? ORDER BY date DESC",
            (goal_id,),
        ).fetchall()
        goal["contributions"] = [dict(c) for c in contribs]
        return goal
    except Exception:
        return None
    finally:
        conn.close()


def list_goals(profile_id: int, status: str = None) -> list:
    """List savings goals for a profile, optionally filtered by status."""
    conn = db_txns.create_connection()
    if conn is None:
        return []
    try:
        conn.row_factory = _row_dict
        query = "SELECT * FROM savings_goals WHERE profile_id=?"
        params = [profile_id]
        if status:
            query += " AND status=?"
            params.append(status)
        query += " ORDER BY status, target_date NULLS LAST, created_at DESC"
        goals = [dict(r) for r in conn.execute(query, params)]
        # Attach contribution count and total for each goal
        for goal in goals:
            contribs = conn.execute(
                "SELECT SUM(amount) as total, COUNT(*) as count FROM savings_contributions WHERE goal_id=?",
                (goal["id"],),
            ).fetchone()
            if contribs:
                goal["total_contributed"] = contribs["total"] or 0.0
                goal["contribution_count"] = contribs["count"] or 0
            else:
                goal["total_contributed"] = 0.0
                goal["contribution_count"] = 0
        return goals
    except Exception:
        return []
    finally:
        conn.close()


def add_contribution(goal_id: int, profile_id: int, amount: float,
                     date: str = None) -> tuple:
    """Add a contribution to a savings goal. Returns (contribution_id, error_message).

    IMPORTANT: This is an INTERNAL ALLOCATION only. It does NOT:
    - Create an income or expense transaction
    - Modify the user's actual account balance
    - Affect the balance calculator

    The contribution tracks how much the user has mentally allocated
    toward this goal from their available funds.
    """
    if amount <= 0:
        return None, "Contribution amount must be positive."

    # Verify goal exists and belongs to profile
    conn = db_txns.create_connection()
    if conn is None:
        return None, "Database connection failed."
    try:
        goal = conn.execute(
            "SELECT target_amount, current_saved, status FROM savings_goals WHERE id=? AND profile_id=?",
            (goal_id, profile_id),
        ).fetchone()
        if not goal:
            return None, "Goal not found."
        target_amount, current_saved, status = goal
        if status == "completed":
            return None, "Cannot add contributions to a completed goal."
        if current_saved + amount > target_amount:
            return None, (f"Contribution would exceed target amount "
                         f"({inr(current_saved + amount)} > {inr(target_amount)}). "
                         f"Increase the target first if you want to save more.")
    except Exception as e:
        return None, f"Database error: {e}"
    finally:
        conn.close()

    if date is None:
        date = datetime.date.today().isoformat()
    else:
        try:
            datetime.date.fromisoformat(date)
        except Exception:
            return None, "Date must be in YYYY-MM-DD format."

    conn = db_txns.create_connection()
    if conn is None:
        return None, "Database connection failed."
    try:
        with conn:
            # Add contribution
            cur = conn.execute(
                """
                INSERT INTO savings_contributions (goal_id, amount, date)
                VALUES (?, ?, ?)
                """,
                (goal_id, amount, date),
            )
            contrib_id = cur.lastrowid

            # Update goal's current_saved
            conn.execute(
                """
                UPDATE savings_goals
                SET current_saved = current_saved + ?, updated_at = datetime('now')
                WHERE id = ?
                """,
                (amount, goal_id),
            )

            # Check if goal is now completed
            new_saved = current_saved + amount
            if new_saved >= target_amount:
                conn.execute(
                    "UPDATE savings_goals SET status = 'completed', updated_at = datetime('now') WHERE id = ?",
                    (goal_id,),
                )

            return contrib_id, None
    except Exception as e:
        return None, f"Database error: {e}"
    finally:
        conn.close()


def remove_contribution(contrib_id: int, profile_id: int) -> tuple:
    """Remove a contribution. Returns (success, error_message)."""
    conn = db_txns.create_connection()
    if conn is None:
        return False, "Database connection failed."
    try:
        with conn:
            # Get contribution details first
            contrib = conn.execute(
                """
                SELECT sc.amount, sc.goal_id
                FROM savings_contributions sc
                JOIN savings_goals sg ON sc.goal_id = sg.id
                WHERE sc.id = ? AND sg.profile_id = ?
                """,
                (contrib_id, profile_id),
            ).fetchone()
            if not contrib:
                return False, "Contribution not found."
            amount, goal_id = contrib

            # Delete contribution
            cur = conn.execute(
                """
                DELETE FROM savings_contributions
                WHERE id=? AND goal_id IN (SELECT id FROM savings_goals WHERE profile_id=?)
                """,
                (contrib_id, profile_id),
            )
            if cur.rowcount == 0:
                return False, "Contribution not found."

            # Update goal's current_saved
            conn.execute(
                """
                UPDATE savings_goals
                SET current_saved = current_saved - ?, updated_at = datetime('now'),
                    status = CASE WHEN current_saved - ? < target_amount THEN 'active' ELSE 'completed' END
                WHERE id = ?
                """,
                (amount, amount, goal_id),
            )

            return True, None
    except Exception as e:
        return False, f"Database error: {e}"
    finally:
        conn.close()


def get_goal_progress(goal_id: int, profile_id: int) -> dict | None:
    """Get comprehensive progress info for a savings goal."""
    goal = get_goal(goal_id, profile_id)
    if not goal:
        return None

    target = goal["target_amount"]
    saved = goal["current_saved"]
    remaining = max(0, target - saved)
    percentage = round((saved / target * 100) if target > 0 else 0, 1)
    status = goal["status"]

    # Check deadline
    deadline_status = None
    if goal["target_date"]:
        try:
            target_date = datetime.date.fromisoformat(goal["target_date"])
            today = datetime.date.today()
            days_left = (target_date - today).days
            if days_left < 0:
                deadline_status = "overdue"
            elif days_left <= 7:
                deadline_status = "approaching"
            elif days_left <= 30:
                deadline_status = "soon"
        except Exception:
            pass

    return {
        "goal_id": goal_id,
        "name": goal["name"],
        "target": target,
        "saved": saved,
        "remaining": remaining,
        "percentage": percentage,
        "status": status,
        "target_date": goal["target_date"],
        "description": goal.get("description"),
        "deadline_status": deadline_status,
        "contributions": goal.get("contributions", []),
        "contribution_count": goal.get("contribution_count", 0),
    }


def get_all_goals_progress(profile_id: int) -> list:
    """Get progress for all goals."""
    goals = list_goals(profile_id)
    return [get_goal_progress(g["id"], profile_id) for g in goals]


def get_active_goals_summary(profile_id: int) -> dict:
    """Get summary of active goals for dashboard."""
    goals = list_goals(profile_id, status="active")
    if not goals:
        return {"count": 0, "total_target": 0, "total_saved": 0, "goals": []}

    summary = {
        "count": len(goals),
        "total_target": sum(g["target_amount"] for g in goals),
        "total_saved": sum(g["current_saved"] for g in goals),
        "goals": [],
    }
    for g in goals:
        target = g["target_amount"]
        saved = g["current_saved"]
        summary["goals"].append({
            "id": g["id"],
            "name": g["name"],
            "target": target,
            "saved": saved,
            "percentage": round((saved / target * 100) if target > 0 else 0, 1),
            "target_date": g.get("target_date"),
        })
    return summary


def inr(value: float) -> str:
    """Format as Indian Rupees."""
    return f"₹{value:,.2f}"