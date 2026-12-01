"""Phase 5 bug-fix regression tests: navigation, month selector, bank formats,
financial classification and multi-account review. Offline only.
"""

import datetime
import os
import shutil
import tempfile
import unittest

from config import Config
from database.db import init_db
from database import profiles, transactions as db_txns
from modules import balance_calculator as calc
from modules import csv_import
from modules import transaction_manager as tm

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMPANY_CSV = os.path.join(ROOT, "sample_statements", "company_style_statement.csv")
STUDENT_CSV = os.path.join(ROOT, "spendwise_student_bank_statement_test.csv")

CURRENT_KEY = datetime.date.today().strftime("%Y-%m")


class TempLedger(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_p5fix_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        init_db()
        self.profile_id = profiles.complete_onboarding({
            "name": "Iris", "institution": None, "course": None, "no_fixed_income": True,
            "income_sources": [], "current_balance": 600.0, "savings_target": None,
            "min_balance": None, "spending_priorities": None, "financial_goals": None,
            "top_categories": None, "csv_pref": "import",
        })

    def tearDown(self):
        Config.DATABASE_DIR, Config.DATABASE_FILE = self._orig
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def app(self):
        from streamlit.testing.v1 import AppTest

        at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=45)
        at.run()
        return at


# ---------------------------------------------------------------- navigation

class TestNavigation(TempLedger):
    # 1. Dashboard -> Insights via the View Full Insights button
    def test_dashboard_button_navigates_to_insights(self):
        tm.create(self.profile_id, "expense", 150.0, "Lunch", "Food",
                  datetime.date.today().isoformat(), "UPI")
        at = self.app()
        button = [b for b in at.button if "View Full Insights" in (b.label or "")]
        self.assertTrue(button, "View Full Insights button missing")
        button[0].click().run()
        self.assertFalse(at.exception, at.exception)
        self.assertIn("Financial Insights", at.title[0].value)
        # the single sidebar mechanism reflects the page (no second nav)
        self.assertEqual(at.sidebar.selectbox[0].value, "Insights")

    # 2. Insights -> Dashboard via the sidebar (back direction)
    def test_sidebar_returns_to_dashboard(self):
        at = self.app()
        at.sidebar.selectbox[0].set_value("Insights").run()
        self.assertIn("Financial Insights", at.title[0].value)
        at.sidebar.selectbox[0].set_value("Dashboard").run()
        self.assertFalse(at.exception, at.exception)
        self.assertIn("Welcome back", at.title[0].value)


# ---------------------------------------------------------------- month selector

class TestMonthSelector(TempLedger):
    def _open_insights(self, at):
        at.sidebar.selectbox[0].set_value("Insights").run()
        if at.exception:
            raise AssertionError(f"insights crashed: {at.exception}")
        return at

    # 3. This Month button — no StreamlitWidgetAlreadyInstantiatedError,
    #    works even when the current month has NO transactions
    def test_this_month_button_with_empty_current_month(self):
        tm.create(self.profile_id, "expense", 500.0, "Old rent", "Accommodation",
                  "2026-01-05", "Cash")  # only a historical month exists
        at = self._open_insights(self.app())
        button = [b for b in at.button if "This Month" in (b.label or "")]
        self.assertTrue(button)
        button[0].click().run()
        self.assertFalse(at.exception, at.exception)
        self.assertEqual(at.selectbox(key="insights_month_select").value, 0)
        self.assertTrue(any("current month" in c.value.lower() for c in at.caption),
                        "empty-month note missing")

    # 4. Historical month selection still works after using This Month
    def test_historical_month_selection(self):
        tm.create(self.profile_id, "expense", 500.0, "Old rent", "Accommodation",
                  "2026-01-05", "Cash")
        tm.create(self.profile_id, "income", 900.0, "Salary", "Salary",
                  datetime.date.today().replace(day=3).isoformat(), "Cash")
        at = self._open_insights(self.app())
        [b for b in at.button if "This Month" in (b.label or "")][0].click().run()
        at.selectbox(key="insights_month_select").set_value(1).run()  # back to Jan
        self.assertFalse(at.exception, at.exception)


# ---------------------------------------------------------------- fixtures

class TestCompanyStatement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = csv_import.analyze_csv(open(COMPANY_CSV, "rb").read())

    # 6. Company-style parsing
    def test_parses_without_dropping_rows(self):
        self.assertTrue(self.result["ok"])
        self.assertEqual(self.result["summary"]["total_rows"], 10)
        self.assertEqual(self.result["summary"]["invalid"], 0)

    def test_quoted_comma_amounts_and_named_dates(self):
        amounts = {t["description"]: t["amount"] for t in self.result["transactions"]}
        self.assertEqual(amounts["CHQ PAID TO OFFICE SUPPLIES"], 45000.0)
        dates = [t["date"] for t in self.result["transactions"]]
        self.assertIn("2017-06-29", dates)

    # 8. Running balance never used as amount
    def test_balance_column_excluded(self):
        self.assertEqual(self.result["detected"]["balance"], "BALANCE AMT")
        # the 200 ATM row's balance is 2,499,800 — no transaction may carry it
        self.assertNotIn(2499800.0, [t["amount"] for t in self.result["transactions"]])

    # 10. Refunds and transfers
    def test_transfer_and_refund_classification(self):
        by_desc = {t["description"]: t for t in self.result["transactions"]}
        self.assertEqual(by_desc["TRF FROM  Indiaforensic SERVICES"]["type"], "transfer")
        self.assertEqual(by_desc["FDRL/INTERNAL FUND TRANSFE"]["type"], "transfer")
        self.assertEqual(by_desc["ATM WITHDRAWL"]["type"], "transfer")
        self.assertEqual(by_desc["REFUND FROM AMAZON"]["type"], "refund")
        self.assertEqual(by_desc["SALARY CREDIT AUG"]["type"], "income")
        self.assertEqual(by_desc["UBER TRIP PAYMENT"]["type"], "expense")

    # 7/5. Missing descriptions kept (not discarded), flagged for review
    def test_blank_narrations_kept_and_flagged(self):
        blanks = [t for t in self.result["transactions"]
                  if t["description"] == "Imported transaction"]
        self.assertEqual(len(blanks), 2)
        self.assertTrue(all(t["status"] == "review" for t in blanks))

    # Issue 5: multi-account detection, masked numbers, never a description
    def test_multi_account_masked(self):
        self.assertTrue(self.result["multi_account"])
        self.assertEqual(self.result["accounts"], ["••••1074", "••••8877"])
        for t in self.result["transactions"]:
            self.assertNotIn("409000", t.get("description", ""))

    # unevidenced deposit flagged rather than silently called income
    def test_unevidenced_deposit_flagged(self):
        blank_income = [t for t in self.result["transactions"]
                        if t["description"] == "Imported transaction" and t["type"] == "income"]
        self.assertTrue(any(any("verify" in i for i in t["issues"]) for t in blank_income))


class TestStudentStatement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = csv_import.analyze_csv(open(STUDENT_CSV, "rb").read())

    # 7. Student-style parsing end to end
    def test_all_rows_parse(self):
        self.assertTrue(self.result["ok"])
        self.assertEqual(self.result["summary"]["total_rows"], 30)
        self.assertEqual(self.result["summary"]["invalid"], 0)

    def test_refund_atm_and_evidence_rules(self):
        by_desc = {t["description"]: t for t in self.result["transactions"]}
        self.assertEqual(by_desc["UPI/Refund Amazon"]["type"], "refund")
        self.assertEqual(by_desc["ATM CASH WITHDRAWAL"]["type"], "transfer")
        self.assertEqual(by_desc["UPI/ATM Cash Withdrawal"]["type"], "transfer")
        parent = by_desc["NEFT/Pocket Money from Parent"]
        self.assertEqual((parent["type"], parent["category"]), ("income", "Pocket Money"))
        self.assertFalse(any("verify" in i for i in parent["issues"]))  # evidenced
        swiggy = by_desc["UPI/Swiggy/Order 4821"]
        self.assertEqual(swiggy["type"], "income")
        self.assertTrue(any("verify" in i for i in swiggy["issues"]))  # unevidenced

    def test_mode_column_used(self):
        by_desc = {t["description"]: t for t in self.result["transactions"]}
        self.assertEqual(by_desc["UPI/Swiggy/Order 4821"]["payment_method"], "UPI")
        self.assertEqual(by_desc["NEFT/Pocket Money from Parent"]["payment_method"],
                         "Bank Transfer")


# ------------------------------------------------- import flow + balance math

class TestImportFlow(TempLedger):
    # 9, 11, 12, 13: debit/credit, duplicates, confirmation, balance
    def test_import_balance_math_and_duplicates(self):
        parsed = csv_import.parse_csv_file(open(COMPANY_CSV, "rb").read())
        saved, errors = csv_import.import_transactions(parsed, self.profile_id)
        self.assertEqual(saved, 10, errors)

        totals = db_txns.type_totals(self.profile_id)
        opening = 600.0
        expected = calc.compute_balance(
            opening,
            totals.get("income", (0, 0))[0],
            totals.get("expense", (0, 0))[0],
            totals.get("refund", (0, 0))[0],
        )
        actual = calc.balance_breakdown(self.profile_id, opening)
        self.assertEqual(actual["balance"], expected)
        self.assertEqual(actual["transfers"], 4500200.0)  # excluded from balance

    def test_income_excludes_transfers_and_refunds(self):
        parsed = csv_import.parse_csv_file(open(COMPANY_CSV, "rb").read())
        csv_import.import_transactions(parsed, self.profile_id)
        totals = db_txns.type_totals(self.profile_id)
        self.assertEqual(totals.get("income", (0, 0))[0], 1110000.0)
        self.assertEqual(totals.get("refund", (0, 0))[0], 1250.0)
        self.assertEqual(totals.get("expense", (0, 0))[0], 45320.0)
        self.assertEqual(totals.get("transfer", (0, 0))[0], 4500200.0)
        balance = calc.balance_breakdown(self.profile_id, 600.0)["balance"]
        self.assertEqual(balance, 600.0 + 1110000.0 - 45320.0 + 1250.0)

    def test_reimport_detects_duplicates(self):
        parsed = csv_import.parse_csv_file(open(COMPANY_CSV, "rb").read())
        csv_import.import_transactions(parsed, self.profile_id)
        existing = db_txns.list_transactions(self.profile_id)
        dups, unique = csv_import.detect_duplicates(parsed, existing)
        self.assertEqual(len(dups), len(parsed))
        self.assertEqual(unique, [])


if __name__ == "__main__":
    unittest.main()
