"""Regression tests: Dashboard metrics and Key Insights must describe the same month.

Bug: insights.get_dashboard_summary() used get_available_months()[0] — the newest
month WITH transactions — while the Dashboard metric row used the real calendar
month, so a February-only ledger showed Feb figures under a "This Month" label in
November.
"""

import datetime
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from config import Config
from database.db import init_db
from database import profiles
from modules import balance_calculator as calc
from modules import insights as ins
from modules import transaction_manager as tm

PAST_MONTH = "2026-02"  # the month from the bug report

PAST_ANSWERS = {
    "institution": "DU", "course": "CS", "no_fixed_income": False, "income_sources": [],
    "savings_target": None, "min_balance": None, "spending_priorities": None,
    "financial_goals": None, "top_categories": None, "csv_pref": "fresh",
}


class DashboardMonthCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_dashmonth_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        self.assertTrue(init_db())
        self.current = ins.current_month_key()
        self.assertNotEqual(self.current, PAST_MONTH, "fixture month must be in the past")
        self.opening = 5000.0

    def tearDown(self):
        Config.DATABASE_DIR, Config.DATABASE_FILE = self._orig
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _profile(self, name):
        return profiles.complete_onboarding(dict(PAST_ANSWERS, name=name,
                                                 current_balance=self.opening))

    def add(self, pid, type_, amount, desc, category, month_key, day="05", method="UPI"):
        tm.create(pid, type_, amount, desc, category, f"{month_key}-{day}", method)

    def seed_both_months(self, pid):
        """Feb 2026: income 4350, expenses 3064, refund 200, transfer 3000.
        Current month: income 1000, expenses 400, refund 50, transfer 500."""
        self.add(pid, "income", 4350.0, "Part-time job", "Part-time Job", PAST_MONTH, "05", "Bank Transfer")
        self.add(pid, "expense", 2000.0, "Groceries", "Food", PAST_MONTH, "10")
        self.add(pid, "expense", 1064.0, "Movie tickets", "Entertainment", PAST_MONTH, "15")
        self.add(pid, "refund", 200.0, "Cancelled order refund", "Entertainment", PAST_MONTH, "20")
        self.add(pid, "transfer", 3000.0, "To savings account", "Transfer", PAST_MONTH, "25", "Bank Transfer")
        self.add(pid, "income", 1000.0, "Freelance gig", "Freelancing", self.current, "01", "UPI")
        self.add(pid, "expense", 400.0, "Canteen", "Food", self.current, "02")
        self.add(pid, "refund", 50.0, "Refund for returned dish", "Food", self.current, "03")
        self.add(pid, "transfer", 500.0, "To savings account", "Transfer", self.current, "04", "Bank Transfer")


class TestCurrentMonthMetrics(DashboardMonthCase):
    def setUp(self):
        super().setUp()
        self.pid = self._profile("Neha")
        self.seed_both_months(self.pid)
        self.summary = ins.get_dashboard_summary(self.pid, self.opening)

    def test_this_month_is_the_calendar_month(self):
        self.assertEqual(self.summary["month_key"], self.current)
        start, end = calc.current_month_range()
        self.assertEqual(_month_of(start), self.current)
        self.assertEqual(_month_of(end), self.current)

    def test_monthly_figures_exclude_the_past_month(self):
        self.assertEqual(self.summary["monthly_income"], 1000.0)
        self.assertEqual(self.summary["monthly_expenses"], 400.0)
        self.assertEqual(self.summary["monthly_refunds"], 50.0)
        self.assertEqual(self.summary["transaction_count"], 4)  # incl. this month's transfer
        self.assertTrue(self.summary["has_activity"])

    def test_transfers_excluded_from_income_and_expenses(self):
        self.assertNotIn(3000.0, (self.summary["monthly_income"], self.summary["monthly_expenses"]))
        self.assertEqual(self.summary["monthly_net"], 1000.0 - 400.0 + 50.0)  # refunds added back

    def test_dashboard_row_and_key_insights_agree(self):
        """app.py's own computation must equal the insights summary."""
        start, end = calc.current_month_range()
        month = calc.month_summary(self.pid, start, end)
        self.assertEqual(month["income"], self.summary["monthly_income"])
        self.assertEqual(month["expenses"], self.summary["monthly_expenses"])
        self.assertEqual(month["count"], self.summary["transaction_count"])

    def test_balance_still_covers_full_history(self):
        expected = self.opening + (4350.0 + 1000.0) - (3064.0 + 400.0) + (200.0 + 50.0)
        self.assertEqual(self.summary["current_balance"], expected)


class TestHistoricalMonthStillAvailable(DashboardMonthCase):
    def setUp(self):
        super().setUp()
        self.pid = self._profile("Aarav")
        self.seed_both_months(self.pid)

    def test_summary_can_be_requested_for_the_past_month(self):
        summary = ins.get_dashboard_summary(self.pid, self.opening, month_key=PAST_MONTH)
        self.assertEqual(summary["monthly_income"], 4350.0)
        self.assertEqual(summary["monthly_expenses"], 3064.0)
        self.assertEqual(summary["monthly_net"], 4350.0 - 3064.0 + 200.0)

    def test_insights_page_month_list_contains_the_past_month(self):
        months = ins.get_available_months(self.pid)
        self.assertIn(PAST_MONTH, months)
        self.assertEqual(ins.monthly_analysis(self.pid, PAST_MONTH)["expenses"], 3064.0)


class TestEmptyCurrentMonth(DashboardMonthCase):
    def setUp(self):
        super().setUp()
        self.pid = self._profile("Kabir")
        self.seed_past_only(self.pid)

    def seed_past_only(self, pid):
        self.add(pid, "income", 4350.0, "Part-time job", "Part-time Job", PAST_MONTH, "05", "Bank Transfer")
        self.add(pid, "expense", 2000.0, "Groceries", "Food", PAST_MONTH, "10")
        self.add(pid, "expense", 1064.0, "Movie tickets", "Entertainment", PAST_MONTH, "15")
        self.add(pid, "refund", 200.0, "Cancelled order refund", "Entertainment", PAST_MONTH, "20")
        self.add(pid, "transfer", 3000.0, "To savings account", "Transfer", PAST_MONTH, "25", "Bank Transfer")

    def test_current_month_reports_zero_not_the_latest_data_month(self):
        summary = ins.get_dashboard_summary(self.pid, self.opening)
        self.assertEqual(summary["month_key"], self.current)
        self.assertEqual(summary["monthly_income"], 0.0)
        self.assertEqual(summary["monthly_expenses"], 0.0)
        self.assertEqual(summary["transaction_count"], 0)
        self.assertFalse(summary["has_activity"])
        self.assertIsNone(summary["top_category"])

    def test_balance_is_not_zeroed_with_the_empty_month(self):
        summary = ins.get_dashboard_summary(self.pid, self.opening)
        self.assertEqual(summary["current_balance"], self.opening + 4350.0 - 3064.0 + 200.0)

    def test_insight_says_no_activity_and_names_the_current_month(self):
        items = {i["title"]: i["message"] for i in ins.generate_insights(self.pid, self.current)}
        self.assertIn("No Activity This Month", items)
        self.assertIn(self.current, items["No Activity This Month"])
        self.assertNotIn("Positive Cash Flow", items)  # Feb's surplus must not leak in

    def test_summary_still_returned_for_a_completely_empty_ledger(self):
        empty_pid = self._profile("Fresh")
        summary = ins.get_dashboard_summary(empty_pid, 0.0)
        self.assertEqual(summary["monthly_income"], 0.0)
        self.assertFalse(summary["has_activity"])


class TestDashboardRendersConsistently(DashboardMonthCase):
    def test_dashboard_metric_row_matches_key_insights_on_screen(self):
        pid = self._profile("Meera")
        self.seed_both_months(pid)

        from streamlit.testing.v1 import AppTest

        at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=40)
        at.run()
        self.assertEqual([e.value for e in at.exception], [])

        metrics = {m.label: m.value for m in at.metric}
        month_label = datetime.date.fromisoformat(f"{self.current}-01").strftime("%B %Y")
        self.assertEqual(metrics["Income this month"], metrics[f"Income · {month_label}"])
        self.assertEqual(metrics["Expenses this month"], metrics[f"Expenses · {month_label}"])
        self.assertEqual(metrics["Income this month"], ins.inr(1000.0))
        self.assertEqual(metrics["Expenses this month"], ins.inr(400.0))
        self.assertEqual(metrics["Transactions this month"], "4")
        # February's numbers must not appear anywhere on the Dashboard
        self.assertNotIn(ins.inr(4350.0), metrics.values())
        self.assertNotIn(ins.inr(3064.0), metrics.values())

    def test_no_activity_message_appears_when_current_month_is_empty(self):
        pid = self._profile("Rohan")
        self.add(pid, "expense", 500.0, "Groceries", "Food", PAST_MONTH, "10")

        from streamlit.testing.v1 import AppTest

        at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=40)
        at.run()
        infos = " ".join(i.value for i in at.info)
        self.assertIn("No transactions recorded for", infos)
        self.assertIn(datetime.date.today().strftime("%B %Y"), infos)


def _month_of(iso_date):
    return iso_date[:7]


if __name__ == "__main__":
    unittest.main()
