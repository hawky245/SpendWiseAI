"""Tests for Phase 6: Budget Management and Savings Goals."""

import datetime
import os
import tempfile
import unittest

from config import Config
from database.db import create_connection, init_db
from modules import budget_manager as bm
from modules import savings_manager as sm
from modules import transaction_manager as tm
from modules import balance_calculator as calc
from database import profiles, transactions as db_txns


class TempDatabaseCase(unittest.TestCase):
    """Point every connection at a throwaway DB — the live ledger must never be touched."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_p6_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        self.addCleanup(self._restore_db)
        self.assertTrue(init_db())
        super().setUp()

    def _restore_db(self):
        Config.DATABASE_DIR, Config.DATABASE_FILE = self._orig

    def new_connection(self):
        """Fresh connection to the temp DB — simulates an app restart."""
        return create_connection()


class TestPhase6Budgets(TempDatabaseCase):
    """Test budget management functionality."""

    def setUp(self):
        """Set up a test profile with transactions."""
        super().setUp()
        conn = create_connection()
        # Clean up any existing test data
        with conn:
            conn.execute("DELETE FROM savings_contributions")
            conn.execute("DELETE FROM savings_goals")
            conn.execute("DELETE FROM budgets")
            conn.execute("DELETE FROM transactions")
            conn.execute("DELETE FROM income_source")
            conn.execute("DELETE FROM financial_preference")
            conn.execute("DELETE FROM student_profile")
            conn.execute("DELETE FROM onboarding_status")
        conn.close()

        # Create a test profile
        self.profile_id = profiles.complete_onboarding({
            "name": "Test User Budget",
            "institution": "Test Uni",
            "course": "CS",
            "current_balance": 10000.0,
            "savings_target": 5000.0,
            "min_balance": 1000.0,
            "spending_priorities": ["Food", "Transport"],
            "financial_goals": "Save money",
            "top_categories": ["Food", "Transport"],
            "csv_pref": "import",
            "income_sources": [
                {"type": "Pocket Money", "amount": 5000, "frequency": "monthly", "expected_date": "2026-01-01", "description": "Monthly allowance"}
            ]
        })

        # Add some transactions for testing
        current_month = datetime.date.today().strftime("%Y-%m")
        start = datetime.date.today().replace(day=1)
        if start.month == 12:
            end = start.replace(year=start.year + 1, month=1, day=1) - datetime.timedelta(days=1)
        else:
            end = start.replace(month=start.month + 1, day=1) - datetime.timedelta(days=1)

        # Add food expenses
        db_txns.add_transaction(self.profile_id, "expense", 500.0, "Lunch", "Food", start.isoformat(), "Cash")
        db_txns.add_transaction(self.profile_id, "expense", 300.0, "Dinner", "Food", start.isoformat(), "UPI")
        db_txns.add_transaction(self.profile_id, "expense", 200.0, "Snacks", "Food", start.isoformat(), "Debit Card")

        # Add transport expenses
        db_txns.add_transaction(self.profile_id, "expense", 150.0, "Bus fare", "Transportation", start.isoformat(), "Cash")
        db_txns.add_transaction(self.profile_id, "expense", 100.0, "Metro", "Transportation", start.isoformat(), "UPI")

        # Add a refund
        db_txns.add_transaction(self.profile_id, "refund", 50.0, "Refund for returned item", "Food", start.isoformat(), "Debit Card")

        # Add a transfer (should not count in budget)
        db_txns.add_transaction(self.profile_id, "transfer", 1000.0, "To savings", "Transfer", start.isoformat(), "Bank Transfer")

        self.current_month = current_month

    def test_create_budget(self):
        """Test creating a budget."""
        budget_id, error = bm.create_budget(
            self.profile_id, "Food Budget", "Food", 2000.0, self.current_month, "Monthly food budget"
        )
        self.assertIsNotNone(budget_id)
        self.assertIsNone(error)

        budget = bm.get_budget(budget_id, self.profile_id)
        self.assertEqual(budget["name"], "Food Budget")
        self.assertEqual(budget["category"], "Food")
        self.assertEqual(budget["limit_amount"], 2000.0)
        self.assertEqual(budget["start_month"], self.current_month)
        self.assertEqual(budget["description"], "Monthly food budget")

    def test_create_budget_validation(self):
        """Test budget validation."""
        # Negative amount
        budget_id, error = bm.create_budget(self.profile_id, "Test", "Food", -100, self.current_month)
        self.assertIsNone(budget_id)
        self.assertIsNotNone(error)

        # Invalid category
        budget_id, error = bm.create_budget(self.profile_id, "Test", "InvalidCategory", 1000, self.current_month)
        self.assertIsNone(budget_id)
        self.assertIsNotNone(error)

        # Invalid month format
        budget_id, error = bm.create_budget(self.profile_id, "Test", "Food", 1000, "invalid")
        self.assertIsNone(budget_id)
        self.assertIsNotNone(error)

    def test_duplicate_budget_prevention(self):
        """Test that duplicate budgets for same category/month are prevented."""
        bm.create_budget(self.profile_id, "Food Budget 1", "Food", 2000.0, self.current_month)
        budget_id, error = bm.create_budget(self.profile_id, "Food Budget 2", "Food", 3000.0, self.current_month)
        self.assertIsNone(budget_id)
        self.assertIn("already exists", error)

    def test_edit_budget(self):
        """Test editing a budget."""
        budget_id, _ = bm.create_budget(self.profile_id, "Food Budget", "Food", 2000.0, self.current_month)
        ok, error = bm.update_budget(budget_id, self.profile_id, "Updated Food Budget", "Food", 2500.0, self.current_month, "Updated")
        self.assertTrue(ok)
        self.assertIsNone(error)

        budget = bm.get_budget(budget_id, self.profile_id)
        self.assertEqual(budget["name"], "Updated Food Budget")
        self.assertEqual(budget["limit_amount"], 2500.0)
        self.assertEqual(budget["description"], "Updated")

    def test_delete_budget(self):
        """Test deleting a budget."""
        budget_id, _ = bm.create_budget(self.profile_id, "Food Budget", "Food", 2000.0, self.current_month)
        ok, error = bm.delete_budget(budget_id, self.profile_id)
        self.assertTrue(ok)
        self.assertIsNone(error)

        budget = bm.get_budget(budget_id, self.profile_id)
        self.assertIsNone(budget)

    def test_list_budgets(self):
        """Test listing budgets."""
        bm.create_budget(self.profile_id, "Food Budget", "Food", 2000.0, self.current_month)
        bm.create_budget(self.profile_id, "Transport Budget", "Transportation", 1000.0, self.current_month)

        budgets = bm.list_budgets(self.profile_id, self.current_month)
        self.assertEqual(len(budgets), 2)

        all_budgets = bm.list_budgets(self.profile_id)
        self.assertEqual(len(all_budgets), 2)

    def test_calculate_budget_spending(self):
        """Test budget spending calculation."""
        bm.create_budget(self.profile_id, "Food Budget", "Food", 2000.0, self.current_month)
        bm.create_budget(self.profile_id, "Transport Budget", "Transportation", 1000.0, self.current_month)

        food_spent = bm.calculate_budget_spending(self.profile_id, "Food", self.current_month)
        transport_spent = bm.calculate_budget_spending(self.profile_id, "Transportation", self.current_month)

        # Food: 500 + 300 + 200 = 1000
        self.assertEqual(food_spent, 1000.0)
        # Transport: 150 + 100 = 250
        self.assertEqual(transport_spent, 250.0)

    def test_budget_status(self):
        """Test budget status with alerts."""
        bm.create_budget(self.profile_id, "Food Budget", "Food", 1000.0, self.current_month)
        # Food spending is 1000, limit is 1000 -> 100% (exceeded)

        status = bm.get_budget_status(self.profile_id, bm.get_budget(
            bm.list_budgets(self.profile_id, self.current_month)[0]["id"], self.profile_id
        ))

        self.assertEqual(status["limit"], 1000.0)
        self.assertEqual(status["spent"], 1000.0)
        self.assertEqual(status["remaining"], 0.0)
        self.assertEqual(status["percentage"], 100.0)
        self.assertEqual(status["alert"], "exceeded")

    def test_budget_alerts_thresholds(self):
        """Test budget alert thresholds."""
        # 75% warning - test in previous month
        prev_month = (datetime.date.today().replace(day=1) - datetime.timedelta(days=1)).strftime("%Y-%m")
        # Add transaction in previous month
        prev_start = datetime.date.today().replace(day=1) - datetime.timedelta(days=1)
        prev_start = prev_start.replace(day=1)
        db_txns.add_transaction(self.profile_id, "expense", 750.0, "Food expense", "Food",
                                prev_start.isoformat(), "Cash")

        bm.create_budget(self.profile_id, "Budget Warning", "Food", 1000.0, prev_month)
        status = bm.get_budget_status(self.profile_id, bm.get_budget(
            bm.list_budgets(self.profile_id, prev_month)[0]["id"], self.profile_id
        ))
        # Spent should be 750 in prev month, limit 1000 = 75% -> warning
        self.assertEqual(status["alert"], "warning")

    def test_budget_overview(self):
        """Test budget overview aggregation."""
        bm.create_budget(self.profile_id, "Food Budget", "Food", 2000.0, self.current_month)
        bm.create_budget(self.profile_id, "Transport Budget", "Transportation", 1000.0, self.current_month)

        overview = bm.get_budget_overview(self.profile_id, self.current_month)
        self.assertEqual(overview["budget_count"], 2)
        self.assertEqual(overview["total_budget"], 3000.0)
        self.assertEqual(overview["total_spent"], 1250.0)  # 1000 food + 250 transport
        self.assertEqual(overview["total_remaining"], 1750.0)

    def test_budget_transfers_excluded(self):
        """Test that transfers are not counted in budget spending."""
        bm.create_budget(self.profile_id, "Food Budget", "Food", 2000.0, self.current_month)
        spent = bm.calculate_budget_spending(self.profile_id, "Food", self.current_month)
        # Should be 1000 (500+300+200), not including the 1000 transfer
        self.assertEqual(spent, 1000.0)

    def test_budget_refunds_handled(self):
        """Test that refunds are handled in budget calculation."""
        # Refund of 50 for Food - should reduce effective spending
        # Note: refunds are not expenses, they're separate
        # The budget tracks expenses only, refunds don't reduce the "spent" amount
        # This is by design - refunds are tracked separately
        bm.create_budget(self.profile_id, "Food Budget", "Food", 2000.0, self.current_month)
        spent = bm.calculate_budget_spending(self.profile_id, "Food", self.current_month)
        # Only expenses count, not refunds
        self.assertEqual(spent, 1000.0)

    def test_empty_month_budget(self):
        """Test budget with no transactions in month."""
        next_month = (datetime.date.today().replace(day=1) + datetime.timedelta(days=32)).replace(day=1).strftime("%Y-%m")
        bm.create_budget(self.profile_id, "Future Budget", "Food", 1000.0, next_month)

        status = bm.get_budget_status(self.profile_id, bm.get_budget(
            bm.list_budgets(self.profile_id, next_month)[0]["id"], self.profile_id
        ))
        self.assertEqual(status["spent"], 0.0)
        self.assertEqual(status["remaining"], 1000.0)
        self.assertEqual(status["percentage"], 0.0)
        self.assertIsNone(status["alert"])


class TestPhase6SavingsGoals(TempDatabaseCase):
    """Test savings goals functionality."""

    def setUp(self):
        """Set up a test profile."""
        super().setUp()
        conn = create_connection()
        with conn:
            conn.execute("DELETE FROM savings_contributions")
            conn.execute("DELETE FROM savings_goals")
            conn.execute("DELETE FROM budgets")
            conn.execute("DELETE FROM transactions")
            conn.execute("DELETE FROM income_source")
            conn.execute("DELETE FROM financial_preference")
            conn.execute("DELETE FROM student_profile")
            conn.execute("DELETE FROM onboarding_status")
        conn.close()

        self.profile_id = profiles.complete_onboarding({
            "name": "Test User Savings",
            "institution": "Test Uni",
            "course": "CS",
            "current_balance": 20000.0,
            "savings_target": 5000.0,
            "min_balance": 1000.0,
            "spending_priorities": ["Food"],
            "financial_goals": "Save for laptop",
            "top_categories": ["Food"],
            "csv_pref": "import",
            "income_sources": []
        })

    def test_create_goal(self):
        """Test creating a savings goal."""
        goal_id, error = sm.create_goal(
            self.profile_id, "New Laptop", 60000.0, "2027-12-31", "Gaming laptop"
        )
        self.assertIsNotNone(goal_id)
        self.assertIsNone(error)

        goal = sm.get_goal(goal_id, self.profile_id)
        self.assertEqual(goal["name"], "New Laptop")
        self.assertEqual(goal["target_amount"], 60000.0)
        self.assertEqual(goal["current_saved"], 0.0)
        self.assertEqual(goal["target_date"], "2027-12-31")
        self.assertEqual(goal["description"], "Gaming laptop")
        self.assertEqual(goal["status"], "active")

    def test_create_goal_validation(self):
        """Test savings goal validation."""
        # Negative target
        goal_id, error = sm.create_goal(self.profile_id, "Test", -1000)
        self.assertIsNone(goal_id)
        self.assertIsNotNone(error)

        # Invalid date format
        goal_id, error = sm.create_goal(self.profile_id, "Test", 1000, "invalid-date")
        self.assertIsNone(goal_id)
        self.assertIsNotNone(error)

    def test_edit_goal(self):
        """Test editing a savings goal."""
        goal_id, _ = sm.create_goal(self.profile_id, "Laptop", 50000.0)
        ok, error = sm.update_goal(goal_id, self.profile_id, "Better Laptop", 60000.0, "2027-12-31", "Updated", "active")
        self.assertTrue(ok)
        self.assertIsNone(error)

        goal = sm.get_goal(goal_id, self.profile_id)
        self.assertEqual(goal["name"], "Better Laptop")
        self.assertEqual(goal["target_amount"], 60000.0)
        self.assertEqual(goal["target_date"], "2027-12-31")

    def test_delete_goal(self):
        """Test deleting a goal and its contributions."""
        goal_id, _ = sm.create_goal(self.profile_id, "Laptop", 50000.0)
        sm.add_contribution(goal_id, self.profile_id, 10000.0)

        ok, error = sm.delete_goal(goal_id, self.profile_id)
        self.assertTrue(ok)
        self.assertIsNone(error)

        goal = sm.get_goal(goal_id, self.profile_id)
        self.assertIsNone(goal)

    def test_list_goals(self):
        """Test listing goals."""
        sm.create_goal(self.profile_id, "Goal 1", 10000.0)
        sm.create_goal(self.profile_id, "Goal 2", 20000.0)

        goals = sm.list_goals(self.profile_id)
        self.assertEqual(len(goals), 2)

        active = sm.list_goals(self.profile_id, status="active")
        self.assertEqual(len(active), 2)

    def test_add_contribution(self):
        """Test adding a contribution to a goal."""
        goal_id, _ = sm.create_goal(self.profile_id, "Laptop", 50000.0)

        contrib_id, error = sm.add_contribution(goal_id, self.profile_id, 10000.0)
        self.assertIsNotNone(contrib_id)
        self.assertIsNone(error)

        goal = sm.get_goal(goal_id, self.profile_id)
        self.assertEqual(goal["current_saved"], 10000.0)
        self.assertEqual(len(goal["contributions"]), 1)
        self.assertEqual(goal["contributions"][0]["amount"], 10000.0)

    def test_contribution_exceeds_target(self):
        """Test that contributions cannot exceed target."""
        goal_id, _ = sm.create_goal(self.profile_id, "Laptop", 50000.0)
        sm.add_contribution(goal_id, self.profile_id, 30000.0)

        # Try to add more than remaining
        contrib_id, error = sm.add_contribution(goal_id, self.profile_id, 25000.0)
        self.assertIsNone(contrib_id)
        self.assertIsNotNone(error)
        self.assertIn("exceed target", error)

    def test_contribution_to_completed_goal(self):
        """Test that contributions to completed goals are rejected."""
        goal_id, _ = sm.create_goal(self.profile_id, "Laptop", 50000.0)
        sm.add_contribution(goal_id, self.profile_id, 50000.0)  # Completes the goal

        contrib_id, error = sm.add_contribution(goal_id, self.profile_id, 1000.0)
        self.assertIsNone(contrib_id)
        self.assertIsNotNone(error)
        self.assertIn("completed", error)

    def test_remove_contribution(self):
        """Test removing a contribution."""
        goal_id, _ = sm.create_goal(self.profile_id, "Laptop", 50000.0)
        contrib_id, _ = sm.add_contribution(goal_id, self.profile_id, 10000.0)

        ok, error = sm.remove_contribution(contrib_id, self.profile_id)
        self.assertTrue(ok)
        self.assertIsNone(error)

        goal = sm.get_goal(goal_id, self.profile_id)
        self.assertEqual(goal["current_saved"], 0.0)
        self.assertEqual(len(goal["contributions"]), 0)

    def test_goal_completion(self):
        """Test that goal is marked completed when target reached."""
        goal_id, _ = sm.create_goal(self.profile_id, "Laptop", 50000.0)
        sm.add_contribution(goal_id, self.profile_id, 50000.0)

        goal = sm.get_goal(goal_id, self.profile_id)
        self.assertEqual(goal["status"], "completed")

    def test_goal_progress(self):
        """Test goal progress calculation."""
        goal_id, _ = sm.create_goal(self.profile_id, "Laptop", 50000.0, "2027-12-31")
        sm.add_contribution(goal_id, self.profile_id, 20000.0)

        progress = sm.get_goal_progress(goal_id, self.profile_id)
        self.assertEqual(progress["target"], 50000.0)
        self.assertEqual(progress["saved"], 20000.0)
        self.assertEqual(progress["remaining"], 30000.0)
        self.assertEqual(progress["percentage"], 40.0)
        self.assertEqual(progress["status"], "active")
        self.assertEqual(progress["target_date"], "2027-12-31")

    def test_multiple_active_goals(self):
        """Test multiple active goals."""
        sm.create_goal(self.profile_id, "Goal 1", 10000.0)
        sm.create_goal(self.profile_id, "Goal 2", 20000.0)
        sm.create_goal(self.profile_id, "Goal 3", 30000.0)

        goals = sm.list_goals(self.profile_id, status="active")
        self.assertEqual(len(goals), 3)

        summary = sm.get_active_goals_summary(self.profile_id)
        self.assertEqual(summary["count"], 3)
        self.assertEqual(summary["total_target"], 60000.0)

    def test_goal_deadline_status(self):
        """Test deadline status calculation."""
        today = datetime.date.today()
        # Overdue
        goal_id, _ = sm.create_goal(self.profile_id, "Overdue", 10000.0,
                                    (today - datetime.timedelta(days=10)).isoformat())
        progress = sm.get_goal_progress(goal_id, self.profile_id)
        self.assertEqual(progress["deadline_status"], "overdue")

        # Approaching (within 7 days)
        goal_id, _ = sm.create_goal(self.profile_id, "Approaching", 10000.0,
                                    (today + datetime.timedelta(days=3)).isoformat())
        progress = sm.get_goal_progress(goal_id, self.profile_id)
        self.assertEqual(progress["deadline_status"], "approaching")

        # Soon (within 30 days)
        goal_id, _ = sm.create_goal(self.profile_id, "Soon", 10000.0,
                                    (today + datetime.timedelta(days=15)).isoformat())
        progress = sm.get_goal_progress(goal_id, self.profile_id)
        self.assertEqual(progress["deadline_status"], "soon")

        # No deadline
        goal_id, _ = sm.create_goal(self.profile_id, "No Deadline", 10000.0)
        progress = sm.get_goal_progress(goal_id, self.profile_id)
        self.assertIsNone(progress["deadline_status"])

    def test_contribution_history(self):
        """Test contribution history tracking."""
        goal_id, _ = sm.create_goal(self.profile_id, "Laptop", 50000.0)
        sm.add_contribution(goal_id, self.profile_id, 10000.0, "2026-01-15")
        sm.add_contribution(goal_id, self.profile_id, 5000.0, "2026-02-15")

        goal = sm.get_goal(goal_id, self.profile_id)
        self.assertEqual(len(goal["contributions"]), 2)
        # Should be ordered by date desc
        self.assertEqual(goal["contributions"][0]["date"], "2026-02-15")
        self.assertEqual(goal["contributions"][1]["date"], "2026-01-15")

    def test_contributions_do_not_affect_balance(self):
        """Test that contributions are internal allocations only, don't affect actual balance."""
        opening = 20000.0
        # Check balance before
        breakdown_before = calc.balance_breakdown(self.profile_id, opening)

        goal_id, _ = sm.create_goal(self.profile_id, "Laptop", 50000.0)
        sm.add_contribution(goal_id, self.profile_id, 10000.0)

        # Check balance after - should be unchanged
        breakdown_after = calc.balance_breakdown(self.profile_id, opening)

        self.assertEqual(breakdown_before["balance"], breakdown_after["balance"])
        self.assertEqual(breakdown_before["income"], breakdown_after["income"])
        self.assertEqual(breakdown_before["expenses"], breakdown_after["expenses"])


class TestPhase6Integration(TempDatabaseCase):
    """Integration tests for Phase 6 with existing functionality."""

    def setUp(self):
        """Set up a test profile with transactions."""
        super().setUp()
        conn = create_connection()
        with conn:
            conn.execute("DELETE FROM savings_contributions")
            conn.execute("DELETE FROM savings_goals")
            conn.execute("DELETE FROM budgets")
            conn.execute("DELETE FROM transactions")
            conn.execute("DELETE FROM income_source")
            conn.execute("DELETE FROM financial_preference")
            conn.execute("DELETE FROM student_profile")
            conn.execute("DELETE FROM onboarding_status")
        conn.close()

        self.profile_id = profiles.complete_onboarding({
            "name": "Integration User",
            "institution": "Test Uni",
            "course": "CS",
            "current_balance": 15000.0,
            "savings_target": 5000.0,
            "min_balance": 1000.0,
            "spending_priorities": ["Food", "Transport"],
            "financial_goals": "Save money",
            "top_categories": ["Food", "Transport"],
            "csv_pref": "import",
            "income_sources": []
        })

        # Add transactions
        today = datetime.date.today()
        start = today.replace(day=1)
        db_txns.add_transaction(self.profile_id, "income", 10000.0, "Salary", "Salary", start.isoformat(), "Bank Transfer")
        db_txns.add_transaction(self.profile_id, "expense", 3000.0, "Rent", "Accommodation", start.isoformat(), "Bank Transfer")
        db_txns.add_transaction(self.profile_id, "expense", 2000.0, "Food", "Food", start.isoformat(), "UPI")
        db_txns.add_transaction(self.profile_id, "expense", 1000.0, "Transport", "Transportation", start.isoformat(), "Cash")

    def test_dashboard_budget_summary(self):
        """Test that budget summary works for dashboard."""
        current_month = datetime.date.today().strftime("%Y-%m")
        bm.create_budget(self.profile_id, "Food Budget", "Food", 3000.0, current_month)
        bm.create_budget(self.profile_id, "Transport Budget", "Transportation", 1500.0, current_month)

        overview = bm.get_budget_overview(self.profile_id, current_month)
        self.assertEqual(overview["budget_count"], 2)

    def test_dashboard_savings_summary(self):
        """Test that savings summary works for dashboard."""
        sm.create_goal(self.profile_id, "Laptop", 50000.0)
        sm.create_goal(self.profile_id, "Emergency Fund", 20000.0)
        sm.add_contribution(sm.list_goals(self.profile_id)[0]["id"], self.profile_id, 5000.0)

        summary = sm.get_active_goals_summary(self.profile_id)
        self.assertEqual(summary["count"], 2)
        self.assertEqual(summary["total_saved"], 5000.0)

    def test_profile_isolation(self):
        """Test that budgets and goals are isolated per profile."""
        # Create second profile
        profile_id2 = profiles.complete_onboarding({
            "name": "Another User",
            "institution": "Test Uni",
            "course": "CS",
            "current_balance": 5000.0,
            "savings_target": 1000.0,
            "min_balance": 500.0,
            "spending_priorities": [],
            "financial_goals": "",
            "top_categories": [],
            "csv_pref": "import",
            "income_sources": []
        })

        # Create budget for first profile
        current_month = datetime.date.today().strftime("%Y-%m")
        bm.create_budget(self.profile_id, "My Budget", "Food", 1000.0, current_month)

        # Create budget for second profile
        bm.create_budget(profile_id2, "Their Budget", "Food", 2000.0, current_month)

        # Check isolation
        budgets1 = bm.list_budgets(self.profile_id, current_month)
        budgets2 = bm.list_budgets(profile_id2, current_month)

        self.assertEqual(len(budgets1), 1)
        self.assertEqual(len(budgets2), 1)
        self.assertEqual(budgets1[0]["name"], "My Budget")
        self.assertEqual(budgets2[0]["name"], "Their Budget")

        # Same for goals
        sm.create_goal(self.profile_id, "My Goal", 10000.0)
        sm.create_goal(profile_id2, "Their Goal", 20000.0)

        goals1 = sm.list_goals(self.profile_id)
        goals2 = sm.list_goals(profile_id2)

        self.assertEqual(len(goals1), 1)
        self.assertEqual(len(goals2), 1)
        self.assertEqual(goals1[0]["name"], "My Goal")
        self.assertEqual(goals2[0]["name"], "Their Goal")

    def test_existing_transactions_unaffected(self):
        """Test that existing transaction functionality is unaffected."""
        # Add more transactions
        tm.create(self.profile_id, "expense", 500.0, "Coffee", "Food",
                  datetime.date.today().isoformat(), "Cash")

        # Check transactions still work
        txns = tm.list_for_profile(self.profile_id)
        self.assertGreaterEqual(len(txns), 4)

        # Check balance calculation still works
        opening = 15000.0
        breakdown = calc.balance_breakdown(self.profile_id, opening)
        # Should have income 10000 + expenses (3000+2000+1000+500) = 6500
        self.assertEqual(breakdown["income"], 10000.0)
        self.assertEqual(breakdown["expenses"], 6500.0)


if __name__ == "__main__":
    unittest.main()