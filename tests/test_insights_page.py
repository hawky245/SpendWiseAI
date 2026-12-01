"""Regression tests for the Insights page wiring (Phase 5 UI).

Guards against the two failures seen in production:
1. AttributeError — ui/insights.py calling a modules.insights function that
   does not exist (surfaced when a stale process mixed old and new modules).
2. NameError — ui/insights.py using an unimported name (pd).
"""

import ast
import os
import shutil
import tempfile
import unittest

from config import Config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestInsightsApiContract(unittest.TestCase):
    def _attribute_uses(self, path, alias):
        tree = ast.parse(open(path, encoding="utf-8").read())
        return sorted({n.attr for n in ast.walk(tree)
                       if isinstance(n, ast.Attribute)
                       and isinstance(n.value, ast.Name)
                       and n.value.id == alias})

    def test_all_ins_calls_exist_in_modules_insights(self):
        import sys

        sys.path.insert(0, ROOT)
        from modules import insights as ins

        used = self._attribute_uses(os.path.join(ROOT, "ui", "insights.py"), "ins")
        self.assertTrue(used, "expected ui/insights.py to call insights functions")
        missing = [name for name in used if not hasattr(ins, name)]
        self.assertEqual(missing, [], f"modules.insights is missing: {missing}")

    def test_get_available_months_shape(self):
        import sys

        sys.path.insert(0, ROOT)
        from database import profiles
        from database.db import init_db
        from modules import insights as ins

        tmpdir = tempfile.mkdtemp(prefix="spendwise_ins_")
        orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = tmpdir
        Config.DATABASE_FILE = os.path.join(tmpdir, "spendwise.db")
        try:
            init_db()
            pid = profiles.complete_onboarding({
                "name": "Iris", "institution": None, "course": None,
                "no_fixed_income": True, "income_sources": [],
                "current_balance": 100.0, "savings_target": None, "min_balance": None,
                "spending_priorities": None, "financial_goals": None,
                "top_categories": None, "csv_pref": None,
            })
            self.assertEqual(ins.get_available_months(pid), [])  # empty history safe

            from modules import transaction_manager as tm

            tm.create(pid, "expense", 150.0, "Lunch", "Food", "2026-11-02", "UPI")
            tm.create(pid, "expense", 90.0, "Bus", "Transportation", "2026-10-11", "Cash")
            months = ins.get_available_months(pid)
            self.assertEqual(months[:2], ["2026-11", "2026-10"])  # newest first, YYYY-MM
        finally:
            Config.DATABASE_DIR, Config.DATABASE_FILE = orig
            shutil.rmtree(tmpdir, ignore_errors=True)

    def test_ui_module_has_no_undefined_names(self):
        try:
            import pyflakes.api
            import pyflakes.reporter
        except ImportError:
            self.skipTest("pyflakes not installed (pip install pyflakes) — skipping static check")

        class Quiet:
            def __getattr__(self, _name):
                return lambda *a, **k: None

        path = os.path.join(ROOT, "ui", "insights.py")
        messages = []
        pyflakes.api.checkPath(path, pyflakes.reporter.Reporter(Quiet(), _Collect(messages)))
        undefined = [m for m in messages if "undefined" in m]
        self.assertEqual(undefined, [], f"undefined names in {path}: {undefined}")


class _Collect:
    def __init__(self, sink):
        self.sink = sink

    def write(self, text):
        self.sink.append(str(text))

    def flush(self):
        pass


class TestInsightsPageRenders(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_insu_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        from database.db import init_db
        from database import profiles

        init_db()
        self.profile_id = profiles.complete_onboarding({
            "name": "Iris", "institution": None, "course": None, "no_fixed_income": True,
            "income_sources": [], "current_balance": 600.0, "savings_target": None,
            "min_balance": None, "spending_priorities": None, "financial_goals": None,
            "top_categories": None, "csv_pref": None,
        })

    def tearDown(self):
        Config.DATABASE_DIR, Config.DATABASE_FILE = self._orig
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _open_insights(self):
        from streamlit.testing.v1 import AppTest

        at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=40)
        at.run()
        at.sidebar.selectbox[0].set_value("Insights").run()
        return at

    def test_empty_history_shows_info_not_crash(self):
        at = self._open_insights()
        self.assertEqual([e.value for e in at.exception], [])
        self.assertTrue(any("No transactions yet" in i.value for i in at.info))

    def test_populated_history_renders_without_error(self):
        from modules import transaction_manager as tm

        tm.create(self.profile_id, "expense", 150.0, "Lunch", "Food", "2026-11-02", "UPI")
        tm.create(self.profile_id, "expense", 2000.0, "Rent", "Accommodation",
                   "2026-11-05", "Bank Transfer")
        tm.create(self.profile_id, "income", 5000.0, "Salary", "Salary",
                   "2026-10-20", "Bank Transfer")
        at = self._open_insights()
        self.assertEqual([e.value for e in at.exception], [])


if __name__ == "__main__":
    unittest.main()
