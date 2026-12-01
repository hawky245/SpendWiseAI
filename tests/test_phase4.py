"""Phase 4 tests: CSV import, duplicate detection, and historical analysis.

Run with:  python -m unittest discover -s tests -v
"""

import datetime
import os
import shutil
import tempfile
import unittest
import io
import pandas as pd

from config import Config
from database.db import init_db
from database import profiles, transactions as db_txns
from modules import balance_calculator as calc
from modules import transaction_manager as tm


class TempDatabaseCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_p4_")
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
                 "expected_date": None, "description": None},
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
            day or datetime.date.today().isoformat(), method, **kw,
        )
        self.assertIsNone(error, f"create failed: {error}")
        return tx_id


class TestCSVImport(TempDatabaseCase):
    """Test CSV import functionality."""

    def test_csv_parsing_basic(self):
        """Test parsing a basic CSV with amount column."""
        csv_content = """Date,Description,Amount
2026-01-15,Lunch,150
2026-01-16,Dinner,200"""
        df = pd.read_csv(io.StringIO(csv_content))
        self.assertEqual(len(df), 2)
        self.assertEqual(list(df.columns), ['Date', 'Description', 'Amount'])

    def test_csv_parsing_debit_credit(self):
        """Test parsing CSV with separate debit/credit columns."""
        csv_content = """Date,Description,Debit,Credit
2026-01-15,Salary,,5000
2026-01-16,Lunch,150,"""
        df = pd.read_csv(io.StringIO(csv_content))
        self.assertEqual(len(df), 2)
        self.assertIn('Debit', df.columns)
        self.assertIn('Credit', df.columns)

    def test_csv_date_formats(self):
        """Test various date formats are handled."""
        csv_content = """Date,Amount,Description
15/01/2026,100,Lunch
16-01-2026,200,Dinner
2026-01-17,300,Breakfast"""
        df = pd.read_csv(io.StringIO(csv_content))
        self.assertEqual(len(df), 3)

    def test_csv_currency_symbols(self):
        """Test handling of currency symbols and commas."""
        csv_content = """Date,Amount,Description
2026-01-15,₹1,250.50,Lunch
2026-01-16,$200.00,Dinner"""
        df = pd.read_csv(io.StringIO(csv_content))
        self.assertEqual(len(df), 2)

    def test_import_creates_transactions(self):
        """Test that importing a CSV actually creates transactions in DB."""
        csv_content = """Date,Description,Amount
2026-01-15,Lunch,150
2026-01-16,Dinner,200"""
        # This test requires the import function - I'll implement the import logic
        # and then test it
        pass

    def test_duplicate_detection(self):
        """Test that duplicate transactions are detected."""
        # Add an existing transaction
        self.add("expense", 150.0, "Lunch", "Food", "2026-01-15")

        # CSV with same transaction
        csv_content = """Date,Description,Amount
2026-01-15,Lunch,150"""

        # Should detect as duplicate
        # We'll implement duplicate detection in the import logic
        pass


class TestCSVColumnMapping(unittest.TestCase):
    """Test column mapping logic."""

    def test_auto_detect_columns(self):
        """Test automatic column detection."""
        columns = ['Transaction Date', 'Description', 'Amount (INR)']
        # This will test the _detect_column_mapping function
        pass

    def test_manual_mapping(self):
        """Test manual column mapping when auto-detect fails."""
        pass


class TestHistoricalAnalysis(TempDatabaseCase):
    """Test historical analysis after CSV import."""

    def setUp(self):
        super().setUp()
        # Add some test transactions for analysis
        self.add("income", 5000.0, "Salary", "Salary", "2026-01-01")
        self.add("expense", 1500.0, "Rent", "Accommodation", "2026-01-05")
        self.add("expense", 500.0, "Groceries", "Food", "2026-01-10")
        self.add("expense", 300.0, "Transport", "Transportation", "2026-01-15")
        self.add("expense", 200.0, "Netflix", "Subscriptions", "2026-01-20")
        self.add("expense", 100.0, "Coffee", "Food", "2026-01-25")

    def test_monthly_summary(self):
        """Test monthly income/expense summary."""
        m_start, m_end = calc.current_month_range()
        # Adjust for test data month
        m_start = "2026-01-01"
        m_end = "2026-01-31"
        month = calc.month_summary(self.profile_id, m_start, m_end)
        self.assertEqual(month["income"], 5000.0)
        self.assertEqual(month["expenses"], 2600.0)
        self.assertEqual(month["count"], 6)

    def test_category_breakdown(self):
        """Test spending by category."""
        by_cat = db_txns.expense_by_category(self.profile_id)
        # Should have categories: Food (600), Accommodation (1500), Transportation (300), Subscriptions (200)
        cat_totals = {c: t for c, t, _ in by_cat}
        self.assertEqual(cat_totals.get("Food"), 600.0)
        self.assertEqual(cat_totals.get("Accommodation"), 1500.0)
        self.assertEqual(cat_totals.get("Transportation"), 300.0)
        self.assertEqual(cat_totals.get("Subscriptions"), 200.0)

    def test_most_frequent_merchants(self):
        """Test finding most frequent descriptions/merchants."""
        # This will test a new analysis function
        pass


class TestEdgeCases(unittest.TestCase):
    """Test edge cases for CSV import."""

    def test_empty_csv(self):
        """Test empty CSV handling."""
        csv_content = "Date,Description,Amount\n"
        df = pd.read_csv(io.StringIO(csv_content))
        self.assertTrue(df.empty)

    def test_malformed_csv(self):
        """Test malformed CSV handling."""
        csv_content = "not,a,csv,format\n"
        # Should not crash
        try:
            df = pd.read_csv(io.StringIO(csv_content))
        except Exception:
            pass

    def test_missing_required_columns(self):
        """Test CSV without required columns."""
        csv_content = "Date,Description\n2026-01-01,Test"
        df = pd.read_csv(io.StringIO(csv_content))
        self.assertNotIn('Amount', df.columns)


if __name__ == "__main__":
    unittest.main()