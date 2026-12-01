"""Phase 2 tests: transactions, balance calculation, filters and the parser.

Run with:  python -m unittest discover -s tests -v
"""

import datetime
import os
import shutil
import tempfile
import unittest

from config import Config
from database.db import init_db
from database import profiles, transactions
from modules import balance_calculator as calc
from modules import transaction_manager as tm
from modules.transaction_parser import parse_transactions


def first_item(text):
    result = parse_transactions(text)
    return result["items"][0] if result["items"] else result

TODAY = datetime.date.today()


def iso(days_ago=0, year=None, month=None, day=None):
    if year is not None:
        return datetime.date(year, month, day).isoformat()
    return (TODAY - datetime.timedelta(days=days_ago)).isoformat()


class TempDatabaseCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_p2_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        self.assertTrue(init_db())
        # A completed Phase 1 profile with a known opening balance.
        self.answers = {
            "name": "Riya",
            "institution": "DU",
            "course": None,
            "no_fixed_income": False,
            "income_sources": [
                {"type": "Monthly pocket money", "amount": 3000.0, "frequency": "Monthly",
                 "expected_date": None, "description": None},  # expected, must not hit balance
            ],
            "current_balance": 600.0,
            "savings_target": None,
            "min_balance": None,
            "spending_priorities": ["Food"],
            "financial_goals": None,
            "top_categories": None,
            "csv_pref": "fresh",
        }
        self.profile_id = profiles.complete_onboarding(self.answers)

    def tearDown(self):
        Config.DATABASE_DIR, Config.DATABASE_FILE = self._orig
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def add(self, tx_type, amount, description="t", category=None, day=None,
            method="Cash", **kw):
        category = category or ("Pocket Money" if tx_type == "income" else
                                "Transfer" if tx_type == "transfer" else "Food")
        tx_id, error = tm.create(
            self.profile_id, tx_type, amount, description, category,
            day or iso(), method, **kw,
        )
        self.assertIsNone(error, f"create failed: {error}")
        return tx_id

    def balance(self):
        return calc.balance_breakdown(self.profile_id, 600.0)["balance"]


class TestTransactionCrud(TempDatabaseCase):
    # 1. Adding an income transaction
    def test_add_income(self):
        tx_id = self.add("income", 3000.0, description="pocket money received",
                         category="Pocket Money")
        row = transactions.get_transaction(tx_id, self.profile_id)
        self.assertEqual(row["type"], "income")
        self.assertEqual(row["amount"], 3000.0)
        self.assertIsNotNone(row["created_at"])
        self.assertIsNone(row["updated_at"])

    # 2. Adding an expense transaction
    def test_add_expense(self):
        tx_id = self.add("expense", 200.0, description="lunch", category="Food",
                         method="UPI")
        row = transactions.get_transaction(tx_id, self.profile_id)
        self.assertEqual(row["payment_method"], "UPI")

    # 3. Adding a refund (optionally linked to an expense)
    def test_add_refund_linked_to_expense(self):
        expense_id = self.add("expense", 500.0, description="returned shoes",
                              category="Shopping")
        refund_id = self.add("refund", 100.0, description="partial refund",
                             category="Shopping", linked_expense_id=expense_id)
        row = transactions.get_transaction(refund_id, self.profile_id)
        self.assertEqual(row["linked_expense_id"], expense_id)
        # refund is NOT income: income total stays 0
        totals = transactions.type_totals(self.profile_id)
        self.assertNotIn("income", totals)

    def test_refund_link_rejects_non_expense(self):
        income_id = self.add("income", 300.0, category="Gift")
        _, error = tm.create(self.profile_id, "refund", 100.0, "bad link", "Food",
                             iso(), "Cash", linked_expense_id=income_id)
        self.assertIsNotNone(error)

    # 4. Adding a transfer
    def test_add_transfer(self):
        self.add("transfer", 500.0, description="to savings account")

    # 7. Editing a transaction
    def test_edit_transaction(self):
        tx_id = self.add("expense", 200.0, description="lunch")
        ok, error = tm.update(tx_id, self.profile_id, "expense", 250.0, "dinner",
                              "Food", iso(), "Cash")
        self.assertTrue(ok, error)
        row = transactions.get_transaction(tx_id, self.profile_id)
        self.assertEqual(row["amount"], 250.0)
        self.assertEqual(row["description"], "dinner")
        self.assertIsNotNone(row["updated_at"])

    # 8. Deleting a transaction
    def test_delete_transaction(self):
        tx_id = self.add("expense", 200.0)
        ok, error = tm.delete(tx_id, self.profile_id)
        self.assertTrue(ok, error)
        self.assertIsNone(transactions.get_transaction(tx_id, self.profile_id))
        # deleting another profile's / unknown transaction fails cleanly
        ok, _ = tm.delete(9999, self.profile_id)
        self.assertFalse(ok)


class TestBalanceCalculation(TempDatabaseCase):
    # 5. The required scenario: 600 + 3000 - 200 + 100 (transfer excluded) = 3500
    def test_spec_balance_scenario(self):
        self.add("income", 3000.0, category="Pocket Money")
        self.add("expense", 200.0)
        self.add("refund", 100.0)
        self.add("transfer", 500.0)
        self.assertEqual(self.balance(), 3500.0)

    # 6. Expected/onboarding income does not affect the balance
    def test_expected_income_not_counted(self):
        self.assertEqual(self.balance(), 600.0)  # profile has a 3000/mo expected source

    # 5b. Editing/deleting recalculates the balance
    def test_balance_updates_on_edit_and_delete(self):
        tx_id = self.add("expense", 200.0)
        self.assertEqual(self.balance(), 400.0)
        tm.update(tx_id, self.profile_id, "expense", 500.0, "bigger", "Food", iso(), "Cash")
        self.assertEqual(self.balance(), 100.0)
        tm.delete(tx_id, self.profile_id)
        self.assertEqual(self.balance(), 600.0)

    def test_transfers_never_move_balance(self):
        self.add("transfer", 5000.0)
        self.assertEqual(self.balance(), 600.0)

    # 9. Negative balance is allowed but surfaced
    def test_negative_balance_allowed_with_warning(self):
        tx_id = self.add("expense", 1000.0)  # only 600 available
        self.assertIsNotNone(tx_id)
        balance, breakdown = tm.balance_after(self.profile_id, 600.0)
        self.assertEqual(balance, -400.0)
        self.assertTrue(balance < 0)  # callers warn on this

    def test_opening_balance_untouched_by_transactions(self):
        self.add("expense", 550.0)
        self.add("income", 1000.0)
        summary = profiles.get_profile_summary()
        self.assertEqual(summary["preference"]["current_balance"], 600.0)

    def test_compute_balance_helpers(self):
        self.assertEqual(calc.compute_balance(600, 3000, 200, 100), 3500.0)
        self.assertEqual(calc.compute_balance(None, 0, 100, 0), -100.0)


class TestValidationAndQueries(TempDatabaseCase):
    # 10. Category validation
    def test_category_validation(self):
        _, error = tm.create(self.profile_id, "expense", 10.0, "x", "Pocket Money",
                             iso(), "Cash")
        self.assertIsNotNone(error)
        _, error = tm.create(self.profile_id, "income", 10.0, "x", "Food",
                             iso(), "Cash")
        self.assertIsNotNone(error)

    def test_amount_and_description_validation(self):
        _, error = tm.create(self.profile_id, "expense", 0, "x", "Food", iso(), "Cash")
        self.assertIsNotNone(error)
        _, error = tm.create(self.profile_id, "expense", -50, "x", "Food", iso(), "Cash")
        self.assertIsNotNone(error)
        _, error = tm.create(self.profile_id, "expense", 50, "   ", "Food", iso(), "Cash")
        self.assertIsNotNone(error)

    # 11. Payment method handling
    def test_payment_method_validation(self):
        _, error = tm.create(self.profile_id, "expense", 50, "x", "Food", iso(), "Bitcoin")
        self.assertIsNotNone(error)
        for method in tm.PAYMENT_METHODS:
            tx_id, error = tm.create(self.profile_id, "expense", 50, f"m {method}",
                                     "Food", iso(), method)
            self.assertIsNone(error, method)

    def test_bad_date_rejected(self):
        _, error = tm.create(self.profile_id, "expense", 50, "x", "Food", "2026-13-45", "Cash")
        self.assertIsNotNone(error)

    # 12. Date filtering
    def test_date_filtering(self):
        self.add("expense", 100.0, description="old", day="2026-01-05")
        self.add("expense", 200.0, description="mid", day="2026-06-15")
        self.add("expense", 300.0, description="new", day="2026-11-01")
        rows = tm.list_for_profile(self.profile_id, date_from="2026-06-01", date_to="2026-11-01")
        self.assertEqual({r["description"] for r in rows}, {"mid", "new"})
        rows = tm.list_for_profile(self.profile_id, date_from="2026-10-01")
        self.assertEqual([r["description"] for r in rows], ["new"])

    # 13. Search functionality
    def test_search(self):
        self.add("expense", 150.0, description="lunch at canteen")
        self.add("expense", 90.0, description="bus ticket")
        rows = tm.list_for_profile(self.profile_id, search="lunch")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["description"], "lunch at canteen")

    def test_type_category_filters_and_sort(self):
        self.add("income", 500.0, description="gift", category="Gift", day="2026-01-01")
        self.add("expense", 100.0, description="food1", category="Food", day="2026-02-01")
        self.add("expense", 200.0, description="food2", category="Food", day="2026-03-01")
        rows = tm.list_for_profile(self.profile_id, tx_types=["expense"], categories=["Food"])
        self.assertEqual([r["description"] for r in rows], ["food2", "food1"])  # newest
        rows = tm.list_for_profile(self.profile_id, categories=["Food"], order="oldest")
        self.assertEqual([r["description"] for r in rows], ["food1", "food2"])

    # 14. Multiple transactions
    def test_multiple_transactions(self):
        for i in range(25):
            self.add("expense", 10.0 + i, description=f"item {i}")
        rows = tm.list_for_profile(self.profile_id)
        self.assertEqual(len(rows), 25)
        breakdown = calc.balance_breakdown(self.profile_id, 600.0)
        self.assertEqual(breakdown["expenses"], sum(10.0 + i for i in range(25)))

    def test_month_summary(self):
        first = TODAY.replace(day=1).isoformat()
        self.add("income", 400.0, description="this month", category="Gift", day=first)
        last_month_end = (TODAY.replace(day=1) - datetime.timedelta(days=1)).isoformat()
        self.add("income", 900.0, description="older", category="Gift", day=last_month_end)
        m_start, m_end = calc.current_month_range()
        month = calc.month_summary(self.profile_id, m_start, m_end)
        self.assertEqual(month["income"], 400.0)
        self.assertEqual(month["count"], 1)


class TestPhase1Preservation(TempDatabaseCase):
    # 15. Onboarding data preserved after Phase 2 schema + transactions
    def test_onboarding_data_preserved(self):
        self.add("expense", 50.0)
        summary = profiles.get_profile_summary()
        self.assertEqual(summary["name"], "Riya")
        self.assertEqual(len(summary["income_sources"]), 1)  # expected source intact
        self.assertEqual(summary["preference"]["csv_import_preference"], "fresh")

    # 16. Reinitialising the database without losing data
    def test_reinit_preserves_data(self):
        tx_id = self.add("expense", 200.0)
        self.assertTrue(init_db())
        self.assertTrue(init_db())
        self.assertIsNotNone(transactions.get_transaction(tx_id, self.profile_id))
        self.assertEqual(profiles.get_profile_summary()["name"], "Riya")
        self.assertEqual(self.balance(), 400.0)


class TestTransactionParser(unittest.TestCase):
    # The spec's example sentences
    def test_spec_examples(self):
        cases = [
            ("I spent 150 on lunch.", "expense", 150.0, "Food"),
            ("Received 3000 from parents.", "income", 3000.0, "Pocket Money"),
            ("Paid 500 for internet.", "expense", 500.0, "Subscriptions"),
            ("Bought groceries worth 850 using UPI.", "expense", 850.0, "Food"),
            ("Received a refund of 200.", "refund", 200.0, None),
        ]
        for text, tx_type, amount, category in cases:
            result = first_item(text)
            self.assertEqual(result["status"], "ok", text)
            self.assertEqual(result["type"], tx_type, text)
            self.assertEqual(result["amount"], amount, text)
            if category:
                self.assertEqual(result["category"], category, text)

    def test_examples_use_correct_category_lists(self):
        r = first_item("Received 5000 salary")
        self.assertEqual(r["category"], "Salary")
        r = first_item("I spent 200 on medicine")
        self.assertEqual(r["category"], "Healthcare")
        r = first_item("Bought a book for 350")
        self.assertEqual(r["category"], "Education")

    def test_payment_method_extraction(self):
        r = first_item("Paid 100 for tea using cash")
        self.assertEqual(r["payment_method"], "Cash")
        r = first_item("Paid 99 for data recharge by UPI")
        self.assertEqual(r["payment_method"], "UPI")
        r = first_item("spent 400 on shoes")
        self.assertIsNone(r["payment_method"])

    def test_transfer_detection(self):
        r = first_item("Transferred 1000 to my savings account")
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["type"], "transfer")
        self.assertEqual(r["amount"], 1000.0)

    def test_verbless_amount_without_context_is_ambiguous(self):
        # No verb AND no category evidence: ambiguous, type must not be invented.
        result = parse_transactions("250 for something")
        self.assertEqual(len(result["items"]), 1)
        r = result["items"][0]
        self.assertEqual(r["status"], "ambiguous")
        self.assertEqual(r["amount"], 250.0)
        self.assertIsNone(r["type"])
        # Category evidence is allowed to decide ("lunch" → expense/Food).
        r2 = parse_transactions("250 for lunch")["items"][0]
        self.assertEqual((r2["status"], r2["type"], r2["category"]),
                         ("ok", "expense", "Food"))

    def test_gibberish_yields_no_items(self):
        result = parse_transactions("hello there")
        self.assertEqual(result["items"], [])
        self.assertIsNotNone(result["question"])

    def test_currency_symbols_and_commas(self):
        r = first_item("spent ₹1,250.50 on groceries")
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["amount"], 1250.50)


if __name__ == "__main__":
    unittest.main()
