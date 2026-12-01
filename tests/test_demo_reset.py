"""Tests for the demo-data reset (module + Settings page flow)."""

import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from config import Config
from database.db import create_connection, init_db
from database import profiles
from modules import budget_manager as bm
from modules import demo_reset
from modules import insights as ins
from modules import savings_manager as sm
from modules import transaction_manager as tm
from modules.ai_exceptions import AIKeyMissingError


class ResetCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_reset_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = os.path.join(self.tmpdir, "database")
        Config.DATABASE_FILE = os.path.join(Config.DATABASE_DIR, "spendwise.db")
        os.makedirs(Config.DATABASE_DIR, exist_ok=True)
        self.assertTrue(init_db())
        patcher = patch("ai.ai_client.get_orchestrator", side_effect=AIKeyMissingError())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.month = ins.current_month_key()

    def tearDown(self):
        Config.DATABASE_DIR, Config.DATABASE_FILE = self._orig
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def seed(self, opening=5000.0, minimum=500.0):
        pid = profiles.complete_onboarding({
            "name": "Demo User", "institution": "DU", "course": "CS",
            "no_fixed_income": False,
            "income_sources": [{"type": "Pocket Money", "amount": 2000.0,
                                "frequency": "monthly", "expected_date": None,
                                "description": "From parents"}],
            "current_balance": opening, "savings_target": 1000.0, "min_balance": minimum,
            "spending_priorities": ["Food"], "financial_goals": "Laptop",
            "top_categories": None, "csv_pref": "fresh",
        })
        tm.create(pid, "income", 3000.0, "Salary", "Part-time Job",
                  f"{self.month}-02", "Bank Transfer")
        tm.create(pid, "expense", 450.0, "Lunch", "Food", f"{self.month}-03", "UPI")
        tm.create(pid, "refund", 100.0, "Tiffin refund", "Food", f"{self.month}-04", "UPI")
        tm.create(pid, "transfer", 1000.0, "To savings", "Transfer",
                  f"{self.month}-05", "Bank Transfer")
        bm.create_budget(pid, "Food Budget", "Food", 2000.0, self.month, "")
        goal_id, _ = sm.create_goal(pid, "Laptop Fund", 20000.0, f"{self.month}-27", "")
        sm.add_contribution(goal_id, pid, 1500.0)
        self.pid = pid
        return pid

    def counts(self):
        return demo_reset.row_counts()


class TestFreshDatabase(ResetCase):
    def test_init_db_creates_all_user_tables_empty(self):
        counts = self.counts()
        self.assertEqual(set(counts), set(demo_reset.USER_TABLES))
        self.assertTrue(all(rows == 0 for rows in counts.values()), counts)

    def test_fresh_database_shows_onboarding(self):
        from streamlit.testing.v1 import AppTest

        at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60)
        at.run()
        self.assertEqual([e.value for e in at.exception], [])
        self.assertIn("onb", at.session_state)          # onboarding state created
        self.assertNotIn("Welcome back", " ".join(t.value for t in at.title))


class TestResetModule(ResetCase):
    def test_reset_clears_every_user_table(self):
        self.seed()
        before = self.counts()
        self.assertTrue(any(before.values()), before)

        result = demo_reset.reset_demo_user()

        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(set(result["remaining"].values()), {0})
        self.assertEqual(result["deleted"]["transactions"], 4)
        self.assertEqual(result["deleted"]["student_profile"], 1)
        self.assertEqual(result["deleted"]["savings_contributions"], 1)
        self.assertEqual(self.counts(), {t: 0 for t in demo_reset.USER_TABLES})

    def test_schema_and_foreign_keys_survive(self):
        self.seed()
        result = demo_reset.reset_demo_user()

        self.assertTrue(result["integrity"]["foreign_keys_on"])
        self.assertEqual(result["integrity"]["foreign_key_violations"], 0)
        self.assertEqual(result["integrity"]["integrity_check"], "ok")
        self.assertEqual(result["integrity"]["missing_tables"], [])

        conn = create_connection()
        try:
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue(set(demo_reset.USER_TABLES) <= tables)
            # The schema is untouched: columns and FK definitions are still declared.
            schema = conn.execute(
                "SELECT sql FROM sqlite_master WHERE name='transactions'").fetchone()[0]
            self.assertIn("linked_expense_id", schema)
            self.assertIn("REFERENCES", schema)
        finally:
            conn.close()

    def test_backup_is_written_outside_the_active_database_dir(self):
        self.seed()
        result = demo_reset.reset_demo_user()

        self.assertTrue(result["backup"] and os.path.exists(result["backup"]))
        db_dir = os.path.abspath(Config.DATABASE_DIR) + os.sep
        self.assertFalse(os.path.abspath(result["backup"]).startswith(db_dir),
                         "backups must not live inside the live database directory")
        conn = create_connection()
        try:
            backup = __import__("sqlite3").connect(result["backup"])
            try:
                self.assertEqual(
                    backup.execute("SELECT COUNT(*) FROM transactions").fetchone()[0], 4)
                self.assertEqual(
                    backup.execute("SELECT name FROM student_profile").fetchone()[0],
                    "Demo User")
            finally:
                backup.close()
        finally:
            conn.close()

    def test_reset_without_backup_still_works(self):
        self.seed()
        result = demo_reset.reset_demo_user(make_backup=False)
        self.assertTrue(result["ok"])
        self.assertIsNone(result["backup"])
        self.assertEqual(self.counts(), {t: 0 for t in demo_reset.USER_TABLES})

    def test_empty_database_reset_is_a_noop(self):
        result = demo_reset.reset_demo_user()
        self.assertTrue(result["ok"])
        self.assertEqual(set(result["deleted"].values()), {0})

    def test_autoincrement_counters_restart(self):
        self.seed()
        demo_reset.reset_demo_user()
        again = self.seed()
        rows = tm.list_for_profile(again)
        self.assertLess(max(r["id"] for r in rows), 20,
                        "ids should restart after a reset, not keep climbing")

    def test_reset_does_not_touch_env_or_paths(self):
        env_path = os.path.join(ROOT, ".env")
        before = open(env_path, "rb").read() if os.path.exists(env_path) else None
        db_path = Config.DATABASE_FILE
        self.seed()
        demo_reset.reset_demo_user()

        self.assertEqual(Config.DATABASE_FILE, db_path)
        self.assertTrue(os.path.exists(db_path))          # file reused, not deleted
        if before is not None:
            self.assertEqual(open(env_path, "rb").read(), before)

    def test_failed_backup_aborts_without_deleting(self):
        self.seed()
        with patch.object(demo_reset, "backup_database",
                          side_effect=OSError("disk full")):
            result = demo_reset.reset_demo_user()
        self.assertFalse(result["ok"])
        self.assertIn("Backup failed", result["error"])
        self.assertGreater(self.counts()["transactions"], 0, "data must survive")


class TestSettingsResetFlow(ResetCase):
    def _settings(self):
        from streamlit.testing.v1 import AppTest

        at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60)
        at.run()
        at.sidebar.selectbox[0].set_value("Settings").run()
        self.assertEqual([e.value for e in at.exception], [])
        return at

    def _button(self, at, label):
        return next(b for b in at.button if label in b.label)

    def test_settings_page_documents_the_reset_section(self):
        at = self._settings()
        headings = " ".join(s.value for s in at.subheader)
        self.assertIn("Demo Data Management", headings)

    def _unlocked_confirm(self, at):
        return [b for b in at.button
                if "Confirm reset" in b.label and "type RESET" not in b.label]

    def test_confirm_button_is_locked_until_RESET_is_typed(self):
        self.seed()
        at = self._settings()
        self._button(at, "Reset Demo User").set_value(True).run()

        self.assertTrue(any("permanently deletes" in w.value for w in at.warning))
        self.assertEqual(self._unlocked_confirm(at), [], "confirm must not exist yet")
        self.assertEqual(self.counts()["transactions"], 4, "nothing may delete yet")

        at.text_input(key="demo_reset_phrase").set_value("reset").run()   # wrong case
        self.assertEqual(self._unlocked_confirm(at), [])
        self.assertEqual(self.counts()["transactions"], 4)

    def test_cancel_keeps_every_record(self):
        self.seed()
        at = self._settings()
        self._button(at, "Reset Demo User").set_value(True).run()
        self._button(at, "Cancel").set_value(True).run()

        after = self.counts()
        self.assertEqual(after["transactions"], 4)
        self.assertEqual(after["student_profile"], 1)
        self.assertNotEqual(getattr(at.session_state, "demo_reset_stage", None), "confirm")

    def test_full_reset_returns_to_onboarding_with_a_success_message(self):
        self.seed()
        at = self._settings()
        self._button(at, "Reset Demo User").set_value(True).run()
        at.text_input(key="demo_reset_phrase").set_value("RESET").run()
        self._button(at, "Confirm reset").set_value(True).run()

        self.assertEqual(self.counts(), {t: 0 for t in demo_reset.USER_TABLES})
        self.assertEqual([e.value for e in at.exception], [])
        successes = " ".join(s.value for s in at.success)
        self.assertIn("reset complete", successes.lower())
        self.assertIn("database_backups", successes)

        # Landed back on the fresh onboarding screen, with a clean chat history.
        self.assertEqual(at.session_state.nav_select, "Dashboard")
        self.assertNotIn("ai_messages", at.session_state)
        self.assertIn("onb", at.session_state)

    def test_reset_button_disabled_when_nothing_stored(self):
        at = self._settings()
        reset_buttons = [b for b in at.button if "Reset Demo User" in b.label]
        self.assertTrue(reset_buttons)
        self.assertTrue(reset_buttons[0].disabled)
        self.assertTrue(any("Nothing to reset" in i.value for i in at.info))

    def test_provider_section_untouched_by_the_new_page(self):
        at = self._settings()
        metrics = {m.label: m.value for m in at.metric}
        self.assertIn(metrics.get("API key set"), ("Yes", "No", None))
        rendered = " ".join([c.value for c in at.caption] + [m.value for m in at.markdown])
        self.assertNotIn("nvapi-", rendered)
        self.assertNotIn("sk-", rendered)


if __name__ == "__main__":
    unittest.main()
