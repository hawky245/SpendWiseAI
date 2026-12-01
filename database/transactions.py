"""SQL layer for Phase 2 transactions. All queries are parameterised."""

import sqlite3

from database.db import create_connection

TransactionTypes = ("income", "expense", "refund", "transfer")

_columns = (
    "id, profile_id, type, amount, description, category, date, "
    "payment_method, notes, linked_expense_id, created_at, updated_at"
)


def _rows(result):
    result.row_factory = lambda cur, row: {d[0]: row[i] for i, d in enumerate(cur.description)}
    return [dict(r) for r in result.fetchall()]


def add_transaction(profile_id, tx_type, amount, description, category, date,
                    payment_method, notes=None, linked_expense_id=None):
    conn = create_connection()
    if conn is None:
        return None
    try:
        with conn:
            cur = conn.execute(
                """
                INSERT INTO transactions
                    (profile_id, type, amount, description, category, date,
                     payment_method, notes, linked_expense_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (profile_id, tx_type, amount, description, category, date,
                 payment_method, notes, linked_expense_id),
            )
            return cur.lastrowid
    except sqlite3.Error as e:
        print(f"Error adding transaction: {e}")
        return None
    finally:
        conn.close()


def update_transaction(tx_id, profile_id, tx_type, amount, description, category, date,
                       payment_method, notes=None, linked_expense_id=None):
    conn = create_connection()
    if conn is None:
        return False
    try:
        with conn:
            cur = conn.execute(
                """
                UPDATE transactions
                SET type=?, amount=?, description=?, category=?, date=?,
                    payment_method=?, notes=?, linked_expense_id=?, updated_at=datetime('now')
                WHERE id=? AND profile_id=?
                """,
                (tx_type, amount, description, category, date, payment_method,
                 notes, linked_expense_id, tx_id, profile_id),
            )
            return cur.rowcount == 1
    except sqlite3.Error as e:
        print(f"Error updating transaction: {e}")
        return False
    finally:
        conn.close()


def delete_transaction(tx_id, profile_id):
    conn = create_connection()
    if conn is None:
        return False
    try:
        with conn:
            cur = conn.execute(
                "DELETE FROM transactions WHERE id=? AND profile_id=?", (tx_id, profile_id)
            )
            return cur.rowcount == 1
    except sqlite3.Error as e:
        print(f"Error deleting transaction: {e}")
        return False
    finally:
        conn.close()


def get_transaction(tx_id, profile_id):
    conn = create_connection()
    if conn is None:
        return None
    try:
        rows = _rows(conn.execute(
            f"SELECT {_columns} FROM transactions WHERE id=? AND profile_id=?",
            (tx_id, profile_id),
        ))
        return rows[0] if rows else None
    except sqlite3.Error as e:
        print(f"Error reading transaction: {e}")
        return None
    finally:
        conn.close()


def list_transactions(profile_id, tx_types=None, categories=None, date_from=None,
                      date_to=None, search=None, order="newest"):
    """Fetch transactions with optional filters; order is 'newest' or 'oldest'."""
    conn = create_connection()
    if conn is None:
        return []
    query = f"SELECT {_columns} FROM transactions WHERE profile_id=?"
    params = [profile_id]
    if tx_types:
        query += f" AND type IN ({', '.join('?' * len(tx_types))})"
        params.extend(tx_types)
    if categories:
        query += f" AND category IN ({', '.join('?' * len(categories))})"
        params.extend(categories)
    if date_from:
        query += " AND date >= ?"
        params.append(date_from)
    if date_to:
        query += " AND date <= ?"
        params.append(date_to)
    if search:
        query += " AND (description LIKE ? OR IFNULL(notes,'') LIKE ?)"
        needle = f"%{search}%"
        params.extend([needle, needle])
    direction = "ASC" if order == "oldest" else "DESC"
    query += f" ORDER BY date {direction}, id {direction}"
    try:
        return _rows(conn.execute(query, params))
    except sqlite3.Error as e:
        print(f"Error listing transactions: {e}")
        return []
    finally:
        conn.close()


def type_totals(profile_id):
    """{type: (sum, count)} over all transactions of the profile."""
    conn = create_connection()
    if conn is None:
        return {}
    try:
        rows = _rows(conn.execute(
            "SELECT type, SUM(amount) AS total, COUNT(*) AS n "
            "FROM transactions WHERE profile_id=? GROUP BY type",
            (profile_id,),
        ))
        return {r["type"]: (r["total"], r["n"]) for r in rows}
    except sqlite3.Error as e:
        print(f"Error computing totals: {e}")
        return {}
    finally:
        conn.close()


def month_totals(profile_id, month_start, month_end):
    """(income, expense, refund, count) for transactions dated in [month_start, month_end]."""
    conn = create_connection()
    if conn is None:
        return (0.0, 0.0, 0.0, 0)
    try:
        rows = _rows(conn.execute(
            "SELECT type, SUM(amount) AS total, COUNT(*) AS n "
            "FROM transactions WHERE profile_id=? AND date BETWEEN ? AND ? GROUP BY type",
            (profile_id, month_start, month_end),
        ))
        totals = {r["type"]: (r["total"], r["n"]) for r in rows}
        count = sum(r["n"] for r in rows)
        return (
            totals.get("income", (0.0, 0))[0],
            totals.get("expense", (0.0, 0))[0],
            totals.get("refund", (0.0, 0))[0],
            count,
        )
    except sqlite3.Error as e:
        print(f"Error computing month totals: {e}")
        return (0.0, 0.0, 0.0, 0)
    finally:
        conn.close()


def expense_by_category(profile_id, date_from=None, date_to=None):
    """[(category, total, count)] for expenses, ordered by spend; AI/insights are read-only."""
    query = "SELECT category, SUM(amount) AS total, COUNT(*) AS n FROM transactions WHERE profile_id=? AND type='expense'"
    params = [profile_id]
    if date_from:
        query += " AND date >= ?"
        params.append(date_from)
    if date_to:
        query += " AND date <= ?"
        params.append(date_to)
    query += " GROUP BY category ORDER BY total DESC"
    conn = create_connection()
    if conn is None:
        return []
    try:
        return [
            (r["category"], r["total"], r["n"])
            for r in _rows(conn.execute(query, params))
        ]
    except sqlite3.Error as e:
        print(f"Error computing category totals: {e}")
        return []
    finally:
        conn.close()


def ledger_signature(profile_id):
    """Cheap (count, sum, max-id) triple to key insight caches to the current data."""
    conn = create_connection()
    if conn is None:
        return (0, 0.0, 0)
    try:
        row = conn.execute(
            "SELECT COUNT(*), IFNULL(SUM(amount), 0), IFNULL(MAX(id), 0) FROM transactions "
            "WHERE profile_id=?",
            (profile_id,),
        ).fetchone()
        return tuple(row)
    except sqlite3.Error:
        return (0, 0.0, 0)
    finally:
        conn.close()
