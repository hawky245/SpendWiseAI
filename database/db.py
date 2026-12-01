import os
import sqlite3

from config import Config

SCHEMA = """
CREATE TABLE IF NOT EXISTS student_profile (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    institution TEXT,
    course TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS income_source (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES student_profile(id) ON DELETE CASCADE,
    source_type TEXT NOT NULL,
    amount REAL,
    frequency TEXT NOT NULL DEFAULT 'irregular'
        CHECK (frequency IN ('weekly','monthly','yearly','one_time','irregular')),
    expected_date TEXT,
    description TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS financial_preference (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL UNIQUE REFERENCES student_profile(id) ON DELETE CASCADE,
    current_balance REAL,
    monthly_savings_target REAL,
    minimum_balance REAL,
    spending_priorities TEXT,
    financial_goals TEXT,
    top_categories TEXT,
    csv_import_preference TEXT CHECK (csv_import_preference IN ('import','fresh')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS onboarding_status (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    profile_id INTEGER REFERENCES student_profile(id) ON DELETE SET NULL,
    status TEXT NOT NULL CHECK (status IN ('in_progress','completed')),
    current_step TEXT,
    answers_json TEXT,
    started_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_income_source_profile
    ON income_source(profile_id);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES student_profile(id) ON DELETE CASCADE,
    type TEXT NOT NULL CHECK (type IN ('income','expense','refund','transfer')),
    amount REAL NOT NULL CHECK (amount > 0),
    description TEXT NOT NULL,
    category TEXT NOT NULL,
    date TEXT NOT NULL,
    payment_method TEXT NOT NULL
        CHECK (payment_method IN ('Cash','UPI','Debit Card','Credit Card','Bank Transfer','Other')),
    notes TEXT,
    linked_expense_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_transactions_profile_date
    ON transactions(profile_id, date);

CREATE TABLE IF NOT EXISTS budgets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES student_profile(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    limit_amount REAL NOT NULL CHECK (limit_amount > 0),
    start_month TEXT NOT NULL,
    description TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS savings_goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES student_profile(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    target_amount REAL NOT NULL CHECK (target_amount > 0),
    current_saved REAL NOT NULL DEFAULT 0.0,
    target_date TEXT,
    description TEXT,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'completed')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS savings_contributions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    goal_id INTEGER NOT NULL REFERENCES savings_goals(id) ON DELETE CASCADE,
    amount REAL NOT NULL CHECK (amount > 0),
    date TEXT NOT NULL DEFAULT (datetime('now')),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_budgets_profile
    ON budgets(profile_id);
CREATE INDEX IF NOT EXISTS idx_savings_goals_profile
    ON savings_goals(profile_id);
CREATE INDEX IF NOT EXISTS idx_savings_contributions_goal
    ON savings_contributions(goal_id);
"""


def create_connection():
    """Open a connection to the SpendWise SQLite database, creating its directory if needed."""
    try:
        os.makedirs(Config.DATABASE_DIR, exist_ok=True)
        conn = sqlite3.connect(Config.DATABASE_FILE)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn
    except sqlite3.Error as e:
        print(f"Database connection error: {e}")
        return None


def init_db():
    """Create Phase 1 tables if missing. Idempotent and safe to call on every start;
    never drops or rewrites existing data. Called explicitly, not on import."""
    conn = create_connection()
    if conn is None:
        return False
    try:
        conn.executescript(SCHEMA)
        conn.commit()
        return True
    except sqlite3.Error as e:
        print(f"Database initialisation error: {e}")
        return False
    finally:
        conn.close()
