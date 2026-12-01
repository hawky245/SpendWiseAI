"""Regression tests for the Phase 6 budget-creation FOREIGN KEY failure.

Root cause: ui pages cached the onboarding profile summary in st.session_state
across reruns, while tests/test_phase6.py wiped and rebuilt the LIVE database
between runs — an open session kept a deleted profile id and passed it straight
to INSERT INTO budgets, so SQLite's FK constraint rejected it.
"""

import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from config import Config
from database.db import create_connection, init_db
from database import profiles
from modules import budget_manager as bm
from modules import savings_manager as sm


class TempP6Case(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_p6fix_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        self.assertTrue(init_db())
        self.answers = {
            "name": "Regression User",
            "institution": "DU",
            "course": "CS",
            "current_balance": 10000.0,
            "savings_target": 2000.0,
            "min_balance": 500.0,
            "spending_priorities": ["Food"],
            "financial_goals": None,
            "top_categories": None,
            "csv_pref": "fresh",
            "income_sources": [],
        }
        self.profile_id = profiles.complete_onboarding(self.answers)

    def tearDown(self):
        Config.DATABASE_DIR, Config.DATABASE_FILE = self._orig
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _second_profile(self, name="Other User"):
        answers = dict(self.answers, name=name, current_balance=1000.0)
        return profiles.complete_onboarding(answers)


class TestBudgetAndGoalCreation(TempP6Case):
    def test_create_budget_for_existing_profile(self):
        budget_id, error = bm.create_budget(self.profile_id, "Food", "Food", 2000.0, "2026-11")
        self.assertIsNone(error)
        self.assertIsNotNone(budget_id)

    def test_create_multiple_category_budgets(self):
        first, e1 = bm.create_budget(self.profile_id, "Food", "Food", 2000.0, "2026-11")
        second, e2 = bm.create_budget(self.profile_id, "Rent", "Accommodation", 8000.0, "2026-11")
        third, e3 = bm.create_budget(self.profile_id, "Fun", "Entertainment", 500.0, "2026-11")
        self.assertEqual([e1, e2, e3], [None, None, None])
        months = bm.list_budgets(self.profile_id, "2026-11")
        self.assertEqual({b["id"] for b in months}, {first, second, third})

    def test_budget_persists_across_connections(self):
        bm.create_budget(self.profile_id, "Food", "Food", 2000.0, "2026-11")
        conn = create_connection()  # a brand-new connection == app restart
        try:
            count = conn.execute(
                "SELECT COUNT(*) FROM budgets WHERE profile_id=?", (self.profile_id,)
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 1)

    def test_create_goal_for_same_profile(self):
        goal_id, error = sm.create_goal(self.profile_id, "Laptop", 50000.0, "2027-06-01")
        self.assertIsNone(error)
        contrib_id, c_error = sm.add_contribution(goal_id, self.profile_id, 5000.0)
        self.assertIsNone(c_error)
        progress = sm.get_goal_progress(goal_id, self.profile_id)
        self.assertEqual(progress["saved"], 5000.0)


class TestInvalidProfileRejectedSafely(TempP6Case):
    def _assert_safe_error(self, error):
        self.assertIsNotNone(error)
        self.assertNotIn("FOREIGN KEY", error)
        self.assertNotIn("Database error", error)

    def test_nonexistent_profile_id_rejected_for_budget(self):
        _, error = bm.create_budget(999999, "Food", "Food", 2000.0, "2026-11")
        self._assert_safe_error(error)

    def test_none_profile_id_rejected_for_budget(self):
        _, error = bm.create_budget(None, "Food", "Food", 2000.0, "2026-11")
        self._assert_safe_error(error)

    def test_nonexistent_profile_id_rejected_for_goal(self):
        _, error = sm.create_goal(999999, "Laptop", 50000.0)
        self._assert_safe_error(error)

    def test_deleted_profile_id_gets_clear_message(self):
        """The exact reported bug: an id cached by the UI after its row vanished."""
        ghost_id = self._second_profile("Ghost User")
        conn = create_connection()
        with conn:
            conn.execute("DELETE FROM student_profile WHERE id=?", (ghost_id,))
        _, error = bm.create_budget(ghost_id, "Food", "Food", 2000.0, "2026-11")
        self._assert_safe_error(error)
        self.assertIn("onboarding", error)
        _, error = sm.create_goal(ghost_id, "Laptop", 50000.0)
        self._assert_safe_error(error)


class TestProfileIsolationOnDeletes(TempP6Case):
    def test_remove_contribution_scoped_to_owner(self):
        other = self._second_profile()
        goal_id, _ = sm.create_goal(self.profile_id, "Laptop", 50000.0)
        contrib_id, _ = sm.add_contribution(goal_id, self.profile_id, 5000.0)

        ok, error = sm.remove_contribution(contrib_id, other)
        self.assertFalse(ok)
        self.assertEqual(error, "Contribution not found.")
        self.assertEqual(sm.get_goal_progress(goal_id, self.profile_id)["saved"], 5000.0)

        ok, error = sm.remove_contribution(contrib_id, self.profile_id)
        self.assertTrue(ok)
        self.assertEqual(sm.get_goal_progress(goal_id, self.profile_id)["saved"], 0.0)

    def test_delete_goal_only_touches_own_contributions(self):
        other = self._second_profile()
        my_goal, _ = sm.create_goal(self.profile_id, "Mine", 10000.0)
        their_goal, _ = sm.create_goal(other, "Theirs", 10000.0)
        sm.add_contribution(my_goal, self.profile_id, 1000.0)
        their_contrib, _ = sm.add_contribution(their_goal, other, 2000.0)

        ok, _ = sm.delete_goal(my_goal, self.profile_id)
        self.assertTrue(ok)
        conn = create_connection()
        try:
            rows = conn.execute(
                "SELECT id, goal_id FROM savings_contributions"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(rows, [(their_contrib, their_goal)])


class TestContextRefreshesFromDatabase(TempP6Case):
    def test_summary_follows_profile_change_without_cache(self):
        first = profiles.get_active_profile_summary()
        self.assertEqual(first["id"], self.profile_id)
        conn = create_connection()
        with conn:
            conn.execute("DELETE FROM student_profile WHERE id=?", (self.profile_id,))
        self.assertIsNone(profiles.get_active_profile_summary())


class TestBudgetsPageEndToEnd(unittest.TestCase):
    """The reported user flow: open the Budgets page and submit the create form."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_p6apptest_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        self.assertTrue(init_db())
        self.profile_id = profiles.complete_onboarding({
            "name": "Page User",
            "institution": "DU",
            "course": "CS",
            "current_balance": 5000.0,
            "savings_target": None,
            "min_balance": None,
            "spending_priorities": None,
            "financial_goals": None,
            "top_categories": None,
            "csv_pref": "fresh",
            "income_sources": [],
        })

    def tearDown(self):
        Config.DATABASE_DIR, Config.DATABASE_FILE = self._orig
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_budgets_page_form_creates_budget(self):
        from streamlit.testing.v1 import AppTest

        at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=40)
        at.run()
        at.sidebar.selectbox[0].set_value("Budgets").run()
        self.assertEqual([e.value for e in at.exception], [])

        at.text_input[0].set_value("Food Budget")     # Budget Name
        at.number_input[0].set_value(2500.0)          # Monthly Limit
        at.text_input[1].set_value("2026-11")         # Start Month
        submit = next(b for b in at.button if "Create Budget" in b.label)
        submit.set_value(True).run()

        self.assertEqual([e.value for e in at.exception], [])
        self.assertEqual([e.value for e in at.error], [])
        budgets = bm.list_budgets(self.profile_id)
        self.assertEqual(len(budgets), 1)
        self.assertEqual(budgets[0]["name"], "Food Budget")
        self.assertEqual(budgets[0]["limit_amount"], 2500.0)


if __name__ == "__main__":
    unittest.main()
