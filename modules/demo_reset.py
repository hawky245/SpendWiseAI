"""Demo-data reset for the local single-user ledger.

Purpose: let a demo be restarted from a clean onboarding without reinstalling the app
or touching configuration. Only USER ROWS are deleted — tables, indexes, schema and
foreign-key enforcement stay exactly as they are, and nothing in .env, secrets, AI
provider config or the theme is read or written here.

The database is copied first using SQLite's online-backup API, into
`<project root>/database_backups/` (git-ignored), so a reset is always recoverable.

No Streamlit imports: this module is business logic and is unit-tested directly.
"""

import datetime
import os
import sqlite3

from config import Config
from database.db import create_connection

# Child → parent order. Foreign keys are ON in every connection, so a parent row
# cannot be deleted while children still reference it.
USER_TABLES = (
    "savings_contributions",
    "savings_goals",
    "budgets",
    "transactions",
    "income_source",
    "financial_preference",
    "onboarding_status",
    "student_profile",
)

BACKUP_DIRNAME = "database_backups"


def database_path():
    """The SQLite file the app is actually using right now."""
    return Config.DATABASE_FILE


def backup_dir():
    """Backups live OUTSIDE database/ so they can never be mistaken for live data."""
    root = os.path.dirname(os.path.abspath(Config.DATABASE_DIR))
    return os.path.join(root, BACKUP_DIRNAME)


def row_counts():
    """Current row count of every user table (0 for a table that is absent)."""
    conn = create_connection()
    if conn is None:
        return {}
    counts = {}
    try:
        existing = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        for table in USER_TABLES:
            if table in existing:
                counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()
    return counts


def backup_database(filename=None):
    """Copy the live database with SQLite's backup API; returns the backup path."""
    source_path = database_path()
    if not os.path.exists(source_path):
        raise FileNotFoundError(f"No database to back up at {source_path}")

    os.makedirs(backup_dir(), exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    target = os.path.join(backup_dir(), filename or f"spendwise_{stamp}.db")

    source = sqlite3.connect(source_path)
    destination = sqlite3.connect(target)
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()
    return target


def _verify(destination_conn):
    """Post-reset integrity: FK enforcement on, no orphans, schema healthy."""
    fk_enabled = destination_conn.execute("PRAGMA foreign_keys").fetchone()[0]
    orphans = destination_conn.execute("PRAGMA foreign_key_check").fetchall()
    integrity = destination_conn.execute("PRAGMA integrity_check").fetchone()[0]
    tables = {row[0] for row in destination_conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    return {
        "foreign_keys_on": bool(fk_enabled),
        "foreign_key_violations": len(orphans),
        "integrity_check": integrity,
        "missing_tables": [t for t in USER_TABLES if t not in tables],
    }


def reset_demo_user(make_backup=True):
    """Delete every user-specific row in one transaction.

    Returns {"ok", "deleted": {table: n}, "remaining": {table: n}, "backup": path|None,
    "integrity": {...}, "error": str|None}. Never drops a table, never disables
    foreign keys, never touches .env / secrets / theme configuration.
    """
    deleted = {}
    backup_path = None
    try:
        if make_backup and os.path.exists(database_path()):
            backup_path = backup_database()
    except (OSError, sqlite3.Error) as exc:
        return {"ok": False, "deleted": {}, "remaining": row_counts(), "backup": None,
                "integrity": {}, "error": f"Backup failed, nothing was deleted: {exc}"}

    conn = create_connection()
    if conn is None:
        return {"ok": False, "deleted": {}, "remaining": row_counts(), "backup": backup_path,
                "integrity": {}, "error": "Could not open the database."}

    try:
        with conn:  # single transaction: any failure rolls the whole reset back
            for table in USER_TABLES:
                cursor = conn.execute(f"DELETE FROM {table}")
                deleted[table] = cursor.rowcount if cursor.rowcount > 0 else 0
            # Reset AUTOINCREMENT counters so a fresh demo starts from id 1 again.
            counters = conn.execute(
                "SELECT name FROM sqlite_master WHERE name='sqlite_sequence'").fetchone()
            if counters:
                placeholders = ", ".join("?" for _ in USER_TABLES)
                conn.execute(
                    f"DELETE FROM sqlite_sequence WHERE name IN ({placeholders})",
                    USER_TABLES,
                )
        integrity = _verify(conn)
        remaining = {}
        for table in USER_TABLES:
            remaining[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    except sqlite3.Error as exc:
        return {"ok": False, "deleted": deleted, "remaining": row_counts(),
                "backup": backup_path, "integrity": {},
                "error": f"Reset failed and was rolled back: {exc}"}
    finally:
        conn.close()

    ok = (all(count == 0 for count in remaining.values())
          and integrity["foreign_keys_on"]
          and integrity["foreign_key_violations"] == 0
          and integrity["integrity_check"] == "ok"
          and not integrity["missing_tables"])
    error = None if ok else f"Reset reported problems: {integrity}, remaining={remaining}"
    return {"ok": ok, "deleted": deleted, "remaining": remaining, "backup": backup_path,
            "integrity": integrity, "error": error}
