"""CRUD helpers for the Phase 1 financial profile.

All queries are parameterised. The onboarding flow stores its in-progress
answers here so a user can close the app and resume later.
"""

import json
import sqlite3

from database.db import create_connection

Frequencies = {
    "Weekly": "weekly",
    "Monthly": "monthly",
    "Yearly": "yearly",
    "One-time": "one_time",
    "Irregular": "irregular",
}

FrequencyLabels = {v: k for k, v in Frequencies.items()}


def get_onboarding_status():
    """Return the onboarding_status row as a dict, or None if onboarding never started."""
    conn = create_connection()
    if conn is None:
        return None
    try:
        conn.row_factory = _row_dict
        row = conn.execute(
            "SELECT id, profile_id, status, current_step, answers_json, completed_at "
            "FROM onboarding_status WHERE id = 1"
        ).fetchone()
        return dict(row) if row else None
    except sqlite3.Error as e:
        print(f"Error reading onboarding status: {e}")
        return None
    finally:
        conn.close()


def save_onboarding_progress(step, answers):
    """Persist in-progress answers so onboarding can be resumed later."""
    conn = create_connection()
    if conn is None:
        return False
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO onboarding_status (id, status, current_step, answers_json, updated_at)
                VALUES (1, 'in_progress', ?, ?, datetime('now'))
                ON CONFLICT(id) DO UPDATE SET
                    status = 'in_progress',
                    current_step = excluded.current_step,
                    answers_json = excluded.answers_json,
                    updated_at = datetime('now')
                """,
                (step, json.dumps(answers)),
            )
        return True
    except sqlite3.Error as e:
        print(f"Error saving onboarding progress: {e}")
        return False
    finally:
        conn.close()


def complete_onboarding(answers):
    """Save profile, income sources and preferences; mark onboarding completed.

    Duplicate profiles are avoided: a profile with the same name (case
    insensitive) is updated in place instead of inserted again.
    Returns the profile id, or None on failure.
    """
    conn = create_connection()
    if conn is None:
        return None
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO student_profile (name, institution, course)
                VALUES (?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    institution = COALESCE(excluded.institution, student_profile.institution),
                    course = COALESCE(excluded.course, student_profile.course),
                    updated_at = datetime('now')
                """,
                (
                    answers.get("name"),
                    answers.get("institution"),
                    answers.get("course"),
                ),
            )
            profile_id = conn.execute(
                "SELECT id FROM student_profile WHERE name = ?",
                (answers.get("name"),),
            ).fetchone()[0]

            conn.execute(
                "DELETE FROM income_source WHERE profile_id = ?", (profile_id,)
            )
            for source in answers.get("income_sources") or []:
                conn.execute(
                    """
                    INSERT INTO income_source
                        (profile_id, source_type, amount, frequency, expected_date, description)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        profile_id,
                        source.get("type"),
                        source.get("amount"),
                        Frequencies.get(source.get("frequency"), "irregular"),
                        source.get("expected_date"),
                        source.get("description"),
                    ),
                )

            conn.execute(
                """
                INSERT INTO financial_preference
                    (profile_id, current_balance, monthly_savings_target, minimum_balance,
                     spending_priorities, financial_goals, top_categories, csv_import_preference)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_id) DO UPDATE SET
                    current_balance = excluded.current_balance,
                    monthly_savings_target = excluded.monthly_savings_target,
                    minimum_balance = excluded.minimum_balance,
                    spending_priorities = excluded.spending_priorities,
                    financial_goals = excluded.financial_goals,
                    top_categories = excluded.top_categories,
                    csv_import_preference = excluded.csv_import_preference,
                    updated_at = datetime('now')
                """,
                (
                    profile_id,
                    answers.get("current_balance"),
                    answers.get("savings_target"),
                    answers.get("min_balance"),
                    _to_json(answers.get("spending_priorities")),
                    answers.get("financial_goals"),
                    _to_json(answers.get("top_categories")),
                    answers.get("csv_pref"),
                ),
            )

            conn.execute(
                """
                INSERT INTO onboarding_status
                    (id, profile_id, status, current_step, answers_json, updated_at, completed_at)
                VALUES (1, ?, 'completed', 'done', ?, datetime('now'), datetime('now'))
                ON CONFLICT(id) DO UPDATE SET
                    profile_id = excluded.profile_id,
                    status = 'completed',
                    current_step = 'done',
                    answers_json = excluded.answers_json,
                    updated_at = datetime('now'),
                    completed_at = datetime('now')
                """,
                (profile_id, json.dumps(answers)),
            )
        return profile_id
    except sqlite3.Error as e:
        print(f"Error completing onboarding: {e}")
        return None
    finally:
        conn.close()


def get_profile_summary():
    """Return the completed profile with income sources and preferences, or None."""
    conn = create_connection()
    if conn is None:
        return None
    try:
        conn.row_factory = _row_dict
        status = conn.execute(
            "SELECT profile_id FROM onboarding_status WHERE id = 1 AND status = 'completed'"
        ).fetchone()
        if not status or status["profile_id"] is None:
            return None

        profile = conn.execute(
            "SELECT * FROM student_profile WHERE id = ?", (status["profile_id"],)
        ).fetchone()
        if profile is None:
            return None
        summary = dict(profile)

        summary["income_sources"] = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM income_source WHERE profile_id = ? ORDER BY id",
                (status["profile_id"],),
            )
        ]
        pref = conn.execute(
            "SELECT * FROM financial_preference WHERE profile_id = ?",
            (status["profile_id"],),
        ).fetchone()
        summary["preference"] = dict(pref) if pref else None
        return summary
    except sqlite3.Error as e:
        print(f"Error reading profile summary: {e}")
        return None
    finally:
        conn.close()


def get_active_profile_summary():
    """Profile summary from the database, or None when onboarding isn't completed.

    Page code should call this per run instead of caching the summary across
    reruns: a cached profile id can outlive its student_profile row (test runs,
    manual DB edits) and later writes then fail with a raw FOREIGN KEY error.
    """
    status = get_onboarding_status()
    if not status or status["status"] != "completed":
        return None
    return get_profile_summary()


def _row_dict(cursor, row):
    return {d[0]: row[i] for i, d in enumerate(cursor.description)}


def _to_json(value):
    if value is None:
        return None
    return json.dumps(value)
