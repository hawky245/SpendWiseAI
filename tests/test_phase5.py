"""Phase 5 tests: Financial analytics, insights, and pattern detection.

Run with:  python -m unittest discover -s tests -v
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
from modules import insights, transaction_manager as tm


class TempDatabaseCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_p5_")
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


class TestMonthlyAnalysis(TempDatabaseCase):
    """Test monthly financial analysis calculations."""

    def setUp(self):
        super().setUp()
        # Add transactions across multiple months
        today = datetime.date.today()
        current_month = today.replace(day=1).isoformat()
        last_month = (today.replace(day=1) - datetime.timedelta(days=1)).replace(day=1).isoformat()
        two_months_ago = (today.replace(day=1) - datetime.timedelta(days=32)).replace(day=1).isoformat()

        # Current month
        self.add("income", 5000.0, "Salary", "Salary", current_month)
        self.add("expense", 1500.0, "Rent", "Accommodation", current_month)
        self.add("expense", 500.0, "Groceries", "Food", current_month)
        self.add("expense", 300.0, "Netflix", "Subscriptions", current_month)

        # Last month
        self.add("income", 5000.0, "Salary", "Salary", last_month)
        self.add("expense", 1500.0, "Rent", "Accommodation", last_month)
        self.add("expense", 400.0, "Groceries", "Food", last_month)
        self.add("refund", 100.0, "Return", "Shopping", last_month)

        # Two months ago
        self.add("income", 4000.0, "Freelance", "Freelancing", two_months_ago)
        self.add("expense", 1200.0, "Rent", "Accommodation", two_months_ago)

        self.current_month_key = current_month[:7]
        self.last_month_key = last_month[:7]
        self.two_months_ago_key = two_months_ago[:7]

    def test_monthly_analysis_current_month(self):
        """Test monthly analysis returns correct values."""
        result = insights.monthly_analysis(self.profile_id, self.current_month_key)
        self.assertEqual(result["month_key"], self.current_month_key)
        self.assertEqual(result["income"], 5000.0)
        self.assertEqual(result["expenses"], 2300.0)
        self.assertEqual(result["refunds"], 0.0)
        self.assertEqual(result["net"], 2700.0)
        self.assertEqual(result["transaction_count"], 4)

    def test_monthly_analysis_prev_month_comparison(self):
        """Test month-over-month changes."""
        result = insights.monthly_analysis(self.profile_id, self.current_month_key)
        self.assertEqual(result["prev_income"], 5000.0)
        self.assertEqual(result["prev_expenses"], 1900.0)
        self.assertEqual(result["prev_refunds"], 100.0)
        self.assertEqual(result["prev_net"], 3200.0)

        # Income: 5000 vs 5000 = 0%
        self.assertEqual(result["mom_changes"]["income"], 0.0)
        # Expenses: 2300 vs 1900 = +21.05%
        self.assertAlmostEqual(result["mom_changes"]["expenses"], 21.05, places=1)
        # Refunds: 0 vs 100 = -100%
        self.assertEqual(result["mom_changes"]["refunds"], -100.0)

    def test_last_n_months_analysis(self):
        """Test getting analysis for last N months."""
        results = insights.last_n_months_analysis(self.profile_id, 6)
        self.assertEqual(len(results), 3)
        # Should be ordered newest first
        self.assertEqual(results[0]["month_key"], self.current_month_key)
        self.assertEqual(results[1]["month_key"], self.last_month_key)
        self.assertEqual(results[2]["month_key"], self.two_months_ago_key)

    def test_get_available_months(self):
        """Test getting list of months with transactions."""
        months = insights.get_available_months(self.profile_id)
        self.assertEqual(len(months), 3)
        self.assertEqual(months[0], self.current_month_key)
        self.assertEqual(months[1], self.last_month_key)
        self.assertEqual(months[2], self.two_months_ago_key)


class TestCategoryAnalysis(TempDatabaseCase):
    """Test category-wise spending analysis."""

    def setUp(self):
        super().setUp()
        today = datetime.date.today()
        current_month = today.replace(day=1).isoformat()
        self.current_month_key = current_month[:7]

        self.add("expense", 1000.0, "Lunch", "Food", current_month)
        self.add("expense", 500.0, "Dinner", "Food", current_month)
        self.add("expense", 300.0, "Bus", "Transportation", current_month)
        self.add("expense", 200.0, "Netflix", "Subscriptions", current_month)
        self.add("expense", 100.0, "Book", "Education", current_month)

    def test_category_analysis_current_month(self):
        """Test category breakdown."""
        result = insights.category_analysis(self.profile_id, self.current_month_key)
        self.assertEqual(result["total_expenses"], 2100.0)
        self.assertEqual(len(result["categories"]), 4)

        # Check highest category
        self.assertEqual(result["highest_category"]["category"], "Food")
        self.assertEqual(result["highest_category"]["total"], 1500.0)
        self.assertEqual(result["highest_category"]["percentage"], 1500/2100*100)

    def test_category_analysis_all_time(self):
        """Test category breakdown without month filter."""
        result = insights.category_analysis(self.profile_id, None)
        self.assertEqual(result["total_expenses"], 2100.0)

    def test_category_trend(self):
        """Test category spending trend across months."""
        today = datetime.date.today()
        last_month = (today.replace(day=1) - datetime.timedelta(days=1)).replace(day=1).isoformat()
        self.add("expense", 800.0, "Lunch", "Food", last_month)
        self.add("expense", 600.0, "Dinner", "Food", last_month)

        trend = insights.category_trend(self.profile_id, "Food", months=2)
        self.assertEqual(len(trend), 2)
        # Oldest first
        self.assertEqual(trend[0]["month"], last_month[:7])
        self.assertEqual(trend[0]["total"], 1400.0)
        self.assertEqual(trend[1]["month"], today.replace(day=1).isoformat()[:7])
        self.assertEqual(trend[1]["total"], 1500.0)


class TestMerchantFrequency(TempDatabaseCase):
    """Test merchant/description frequency analysis."""

    def setUp(self):
        super().setUp()
        today = datetime.date.today()
        current_month = today.replace(day=1).isoformat()
        self.current_month_key = current_month[:7]

        self.add("expense", 150.0, "Swiggy", "Food", current_month)
        self.add("expense", 200.0, "Swiggy", "Food", current_month)
        self.add("expense", 100.0, "Zomato", "Food", current_month)
        self.add("expense", 50.0, "Uber", "Transportation", current_month)
        self.add("expense", 50.0, "Uber", "Transportation", current_month)
        self.add("expense", 50.0, "Uber", "Transportation", current_month)

    def test_merchant_frequency(self):
        """Test most frequent merchants."""
        merchants = insights.merchant_frequency(self.profile_id, self.current_month_key, top_n=5)
        self.assertEqual(len(merchants), 3)
        self.assertEqual(merchants[0]["description"], "Uber")
        self.assertEqual(merchants[0]["count"], 3)
        self.assertEqual(merchants[1]["description"], "Swiggy")
        self.assertEqual(merchants[1]["count"], 2)
        self.assertEqual(merchants[2]["description"], "Zomato")
        self.assertEqual(merchants[2]["count"], 1)


class TestRecurringExpenseDetection(TempDatabaseCase):
    """Test recurring expense / subscription detection."""

    def setUp(self):
        super().setUp()
        today = datetime.date.today()
        current = today.replace(day=1)
        self.current_month_key = current.isoformat()[:7]
        # Add monthly Netflix payments - 2 in current month (need >=2 in month for candidate)
        self.add("expense", 649.0, "Netflix", "Subscriptions", current.isoformat())
        self.add("expense", 649.0, "Netflix", "Subscriptions", (current + datetime.timedelta(days=5)).isoformat())
        self.add("expense", 649.0, "Netflix", "Subscriptions", (current - datetime.timedelta(days=30)).isoformat())
        # Add monthly rent - 2 in current month
        self.add("expense", 10000.0, "Rent Payment", "Accommodation", current.isoformat())
        self.add("expense", 10000.0, "Rent Payment", "Accommodation", (current + datetime.timedelta(days=3)).isoformat())
        self.add("expense", 10000.0, "Rent Payment", "Accommodation", (current - datetime.timedelta(days=30)).isoformat())
        # Add irregular expense (not recurring)
        self.add("expense", 500.0, "One-time Purchase", "Shopping", today.isoformat())

    def test_recurring_detection(self):
        """Test detection of recurring expenses."""
        recurring = insights.recurring_expense_detection(self.profile_id, self.current_month_key)
        self.assertEqual(len(recurring), 2)

        # Netflix - subscription category, consistent amount, monthly
        netflix = [r for r in recurring if "netflix" in r["description"].lower()][0]
        self.assertEqual(netflix["avg_amount"], 649.0)
        self.assertEqual(netflix["count"], 3)
        self.assertTrue(netflix["is_likely_subscription"])

        # Rent - accommodation, consistent, monthly
        rent = [r for r in recurring if "rent" in r["description"].lower()][0]
        self.assertEqual(rent["avg_amount"], 10000.0)
        self.assertEqual(rent["count"], 3)
        # Rent is not in Subscriptions category
        self.assertFalse(rent["is_likely_subscription"])

    def test_non_recurring_not_detected(self):
        """Test that irregular expenses are not flagged as recurring."""
        recurring = insights.recurring_expense_detection(self.profile_id, self.current_month_key)
        descs = [r["description"].lower() for r in recurring]
        self.assertNotIn("one-time purchase", descs)

    def test_insufficient_data_no_recurring(self):
        """Test that single transactions don't trigger recurring detection."""
        # Fresh profile with only one transaction per description
        today = datetime.date.today()
        fresh_profile = profiles.complete_onboarding({
            "name": "FreshSingle", "institution": None, "course": None, "no_fixed_income": True,
            "income_sources": [], "current_balance": 1000.0, "savings_target": None,
            "min_balance": None, "spending_priorities": None, "financial_goals": None,
            "top_categories": None, "csv_pref": "fresh",
        })
        tm.create(fresh_profile, "expense", 100.0, "Single Coffee", "Food", today.isoformat(), "Cash")
        recurring = insights.recurring_expense_detection(fresh_profile, today.isoformat()[:7])
        self.assertEqual(len(recurring), 0)


class TestLargeTransactions(TempDatabaseCase):
    """Test unusually large transaction detection."""

    def setUp(self):
        super().setUp()
        today = datetime.date.today()
        current_month = today.replace(day=1).isoformat()
        self.current_month_key = current_month[:7]

        # Normal expenses
        self.add("expense", 100.0, "Coffee", "Food", current_month)
        self.add("expense", 150.0, "Lunch", "Food", current_month)
        self.add("expense", 200.0, "Groceries", "Food", current_month)
        self.add("expense", 120.0, "Transport", "Transportation", current_month)
        # Large expense
        self.add("expense", 5000.0, "Laptop", "Shopping", current_month)

    def test_large_transaction_detection(self):
        """Test statistical outlier detection for large transactions."""
        large = insights.large_transactions(self.profile_id, self.current_month_key, top_n=3)
        self.assertEqual(len(large), 1)
        self.assertEqual(large[0]["description"], "Laptop")
        self.assertEqual(large[0]["amount"], 5000.0)

    def test_no_large_transactions_when_uniform(self):
        """Test no false positives when amounts are similar."""
        # Create a completely fresh profile for this test
        today = datetime.date.today()
        fresh_profile = profiles.complete_onboarding({
            "name": "UniformTest", "institution": None, "course": None, "no_fixed_income": True,
            "income_sources": [], "current_balance": 1000.0, "savings_target": None,
            "min_balance": None, "spending_priorities": None, "financial_goals": None,
            "top_categories": None, "csv_pref": "fresh",
        })
        # Add 10 transactions of exactly 100.0
        for i in range(10):
            tm.create(fresh_profile, "expense", 100.0, f"Item {i}", "Food",
                     today.isoformat(), "Cash")
        large = insights.large_transactions(fresh_profile, today.isoformat()[:7])
        self.assertEqual(len(large), 0)


class TestSpendingPatterns(TempDatabaseCase):
    """Test daily and weekly spending patterns."""

    def setUp(self):
        super().setUp()
        today = datetime.date.today()
        current_month = today.replace(day=1)
        self.current_month = current_month  # Store for test access

        # Add expenses on specific days - Day 1 is highest at 600
        self.add("expense", 300.0, "Day 1", "Food", current_month.isoformat())
        self.add("expense", 300.0, "Day 1", "Food", current_month.isoformat())
        self.add("expense", 500.0, "Day 5", "Shopping", (current_month + datetime.timedelta(days=4)).isoformat())
        self.add("expense", 50.0, "Day 10", "Transportation", (current_month + datetime.timedelta(days=9)).isoformat())

        self.month_key = current_month.isoformat()[:7]

    def test_spending_by_day(self):
        """Test daily spending totals."""
        daily = insights.spending_by_day(self.profile_id, self.month_key)
        # Should have entries for all days in month
        self.assertTrue(len(daily) >= 28)
        # Check specific days
        self.assertEqual(daily[self.current_month.isoformat()], 600.0)  # Day 1: 300+300

    def test_highest_spending_days(self):
        """Test highest spending day detection."""
        top = insights.highest_spending_days(self.profile_id, self.month_key, top_n=3)
        self.assertEqual(len(top), 3)
        self.assertEqual(top[0]["date"], self.current_month.isoformat())
        self.assertEqual(top[0]["total"], 600.0)

    def test_spending_by_weekday(self):
        """Test weekday spending aggregation."""
        weekday = insights.spending_by_weekday(self.profile_id, self.month_key)
        self.assertEqual(len(weekday), 7)
        # Check all days have entries
        for day in ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]:
            self.assertIn(day, weekday)
            self.assertIn("total", weekday[day])
            self.assertIn("count", weekday[day])
            self.assertIn("avg", weekday[day])


class TestInsightsGeneration(TempDatabaseCase):
    """Test personalized insight generation."""

    def setUp(self):
        super().setUp()
        today = datetime.date.today()
        current_month = today.replace(day=1).isoformat()
        last_month = (today.replace(day=1) - datetime.timedelta(days=1)).replace(day=1).isoformat()

        # Current month: income 5000, expenses 2000, net +3000
        self.add("income", 5000.0, "Salary", "Salary", current_month)
        self.add("expense", 1000.0, "Rent", "Accommodation", current_month)
        self.add("expense", 500.0, "Food", "Food", current_month)
        self.add("expense", 300.0, "Netflix", "Subscriptions", current_month)
        self.add("expense", 200.0, "Transport", "Transportation", current_month)

        # Last month: income 4000, expenses 1500, net +2500
        self.add("income", 4000.0, "Salary", "Salary", last_month)
        self.add("expense", 1000.0, "Rent", "Accommodation", last_month)
        self.add("expense", 500.0, "Food", "Food", last_month)

        self.month_key = current_month[:7]

    def test_generate_insights_positive_cash_flow(self):
        """Test insight for positive cash flow."""
        insights_list = insights.generate_insights(self.profile_id, self.month_key)
        titles = [i["title"] for i in insights_list]
        self.assertIn("Positive Cash Flow", titles)

    def test_generate_insights_expense_increase(self):
        """Test insight for expense increase vs last month."""
        # Current: 2000, Last: 1500 = +33% increase
        insights_list = insights.generate_insights(self.profile_id, self.month_key)
        titles = [i["title"] for i in insights_list]
        self.assertIn("Expense Change", titles)
        expense_insight = [i for i in insights_list if i["title"] == "Expense Change"][0]
        self.assertEqual(expense_insight["type"], "warning")

    def test_generate_insights_top_category(self):
        """Test insight for highest spending category."""
        insights_list = insights.generate_insights(self.profile_id, self.month_key)
        titles = [i["title"] for i in insights_list]
        self.assertIn("Top Spending Category", titles)

    def test_generate_insights_recurring_subscriptions(self):
        """Test insight for recurring subscriptions."""
        # Add recurring Netflix with consistent amount
        # First, remove the Netflix from parent setUp by using a different description
        # Actually, the parent setUp already has a Netflix at 300. Let's use a different service.
        today = datetime.date.today()
        current = today.replace(day=1)
        for i in range(3):
            month = current - datetime.timedelta(days=30 * i)
            self.add("expense", 649.0, "Spotify Premium", "Subscriptions", month.isoformat())
        # Add another in current month to have 2+ in current month
        self.add("expense", 649.0, "Spotify Premium", "Subscriptions", current.isoformat())

        insights_list = insights.generate_insights(self.profile_id, self.month_key)
        titles = [i["title"] for i in insights_list]
        self.assertIn("Recurring Subscriptions", titles)

    def test_generate_insights_empty_history(self):
        """Test insights with no transactions."""
        fresh_profile = profiles.complete_onboarding({
            "name": "Fresh", "institution": None, "course": None, "no_fixed_income": True,
            "income_sources": [], "current_balance": 1000.0, "savings_target": None,
            "min_balance": None, "spending_priorities": None, "financial_goals": None,
            "top_categories": None, "csv_pref": "fresh",
        })
        result = insights.generate_insights(fresh_profile)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["title"], "No Data")


class TestDashboardSummary(TempDatabaseCase):
    """Test dashboard summary function."""

    def setUp(self):
        super().setUp()
        today = datetime.date.today()
        current_month = today.replace(day=1).isoformat()
        self.add("income", 5000.0, "Salary", "Salary", current_month)
        self.add("expense", 1500.0, "Rent", "Accommodation", current_month)
        self.add("expense", 500.0, "Food", "Food", current_month)

    def test_dashboard_summary(self):
        """Test compact dashboard summary."""
        summary = insights.get_dashboard_summary(self.profile_id, 600.0)
        self.assertEqual(summary["monthly_income"], 5000.0)
        self.assertEqual(summary["monthly_expenses"], 2000.0)
        self.assertEqual(summary["monthly_net"], 3000.0)
        # Opening 600 + income 5000 - expenses 2000 = 3600
        self.assertEqual(summary["current_balance"], 3600.0)
        self.assertEqual(summary["top_category"], "Accommodation")
        self.assertEqual(summary["top_category_amount"], 1500.0)
        self.assertIsNotNone(summary["top_insight"])
        self.assertEqual(summary["transaction_count"], 3)


class TestEdgeCases(TempDatabaseCase):
    """Test edge cases and error handling."""

    def test_zero_expenses_month(self):
        """Test analysis when month has only income."""
        today = datetime.date.today()
        current_month = today.replace(day=1).isoformat()
        self.add("income", 5000.0, "Salary", "Salary", current_month)

        result = insights.monthly_analysis(self.profile_id, current_month[:7])
        self.assertEqual(result["expenses"], 0.0)
        self.assertEqual(result["net"], 5000.0)

        cat = insights.category_analysis(self.profile_id, current_month[:7])
        self.assertEqual(cat["total_expenses"], 0.0)
        self.assertEqual(cat["highest_category"], None)

    def test_missing_month_data(self):
        """Test analysis for month with no data."""
        result = insights.monthly_analysis(self.profile_id, "2020-01")
        # Returns empty dict structure with zeros, not empty dict
        self.assertEqual(result["income"], 0.0)
        self.assertEqual(result["expenses"], 0.0)
        self.assertEqual(result["net"], 0.0)
        self.assertEqual(result["transaction_count"], 0)

    def test_refund_handling(self):
        """Test that refunds are properly included in net calculation."""
        today = datetime.date.today()
        current_month = today.replace(day=1).isoformat()
        self.add("income", 1000.0, "Salary", "Salary", current_month)
        self.add("expense", 500.0, "Purchase", "Shopping", current_month)
        self.add("refund", 100.0, "Return", "Shopping", current_month)

        result = insights.monthly_analysis(self.profile_id, current_month[:7])
        self.assertEqual(result["income"], 1000.0)
        self.assertEqual(result["expenses"], 500.0)
        self.assertEqual(result["refunds"], 100.0)
        self.assertEqual(result["net"], 600.0)  # 1000 - 500 + 100

    def test_transfer_exclusion(self):
        """Test that transfers don't affect income/expense/net."""
        today = datetime.date.today()
        current_month = today.replace(day=1).isoformat()
        self.add("income", 1000.0, "Salary", "Salary", current_month)
        self.add("transfer", 500.0, "To Savings", "Transfer", current_month)

        result = insights.monthly_analysis(self.profile_id, current_month[:7])
        self.assertEqual(result["income"], 1000.0)
        self.assertEqual(result["expenses"], 0.0)
        self.assertEqual(result["net"], 1000.0)


class TestInrFormatting(unittest.TestCase):
    """Test INR formatting helper."""

    def test_inr_formatting(self):
        self.assertEqual(insights.inr(1000), "₹1,000.00")
        # Python's standard formatting doesn't use lakh/crore separators
        self.assertEqual(insights.inr(100000), "₹100,000.00")
        self.assertEqual(insights.inr(0), "₹0.00")
        self.assertEqual(insights.inr(-500), "₹-500.00")
        self.assertEqual(insights.inr(1234.56), "₹1,234.56")


if __name__ == "__main__":
    unittest.main()