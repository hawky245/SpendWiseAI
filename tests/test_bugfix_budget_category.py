"""Regression tests: category budgets must stay independent in affordability analysis.

Reported: with a ₹1,000 Food budget, no Shopping budget and a ₹25,688 balance, the
assistant claimed a ₹2,000 headphones purchase "exceeds the ₹1,000 remaining across
all budgets". assess_purchase() was falling back to the SUM of every category budget
when the item's own category had none.
"""

import datetime
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from config import Config
from database.db import init_db
from database import profiles
from modules import budget_manager as bm
from modules import financial_analysis as fa
from modules import insights as ins
from modules import intent_handler as ih
from modules import savings_manager as sm
from modules.ai_exceptions import AIKeyMissingError
from modules import transaction_manager as tm


def contract(intent, confidence=0.9, entities=None):
    return {"intent": intent, "confidence": confidence, "entities": entities or {},
            "reply": "", "clarification_question": None}


class BudgetCategoryCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_budgetcat_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        self.assertTrue(init_db())
        no_ai = patch("ai.ai_client.get_orchestrator", side_effect=AIKeyMissingError())
        no_ai.start()
        self.addCleanup(no_ai.stop)
        self.month = ins.current_month_key()
        self.day = f"{self.month}-05"

    def tearDown(self):
        Config.DATABASE_DIR, Config.DATABASE_FILE = self._orig
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def profile(self, name, opening=25688.0, minimum=1000.0):
        pid = profiles.complete_onboarding({
            "name": name, "institution": "DU", "course": "CS", "no_fixed_income": False,
            "income_sources": [], "current_balance": opening, "savings_target": None,
            "min_balance": minimum, "spending_priorities": None, "financial_goals": None,
            "top_categories": None, "csv_pref": "fresh",
        })
        self.pid = pid
        self.opening = opening
        return pid

    def budget(self, category, limit):
        budget_id, error = bm.create_budget(self.pid, f"{category} budget", category,
                                            float(limit), self.month)
        self.assertIsNone(error)
        return budget_id

    def spend(self, amount, desc, category):
        _id, error = tm.create(self.pid, "expense", float(amount), desc, category,
                               self.day, "UPI")
        self.assertIsNone(error)

    def assertNotCrossCategorised(self, computed, other_category):
        self.assertIsNone(computed["checks"]["by_budget"])
        self.assertFalse(computed["budget_configured"])
        joined = " ".join(computed["warnings"])
        self.assertNotIn(other_category, joined)
        for phrase in ("across all your budgets", "across this month's budgets",
                       "total budget"):
            self.assertNotIn(phrase, computed["message"].lower() + " " + joined.lower())


class TestUnbudgetedCategory(BudgetCategoryCase):
    """Scenario 1 — Food budget exists, Shopping budget does not, Shopping purchase."""

    def test_shopping_purchase_is_not_capped_by_the_food_budget(self):
        self.profile("Aman")
        self.budget("Food", 1000)

        computed = fa.assess_purchase(self.pid, 2000.0, "headphones",
                                     opening_balance=self.opening)

        self.assertEqual(computed["category"], "Shopping")
        self.assertEqual(computed["verdict"], "affordable")
        self.assertEqual(computed["balance_after"], 23688.0)
        self.assertIsNone(computed["checks"]["by_budget"])
        self.assertFalse(computed["budget_configured"])
        self.assertTrue(any("No Shopping budget has been set" in r for r in computed["reasons"]))
        self.assertNotCrossCategorised(computed, "Food")

    def test_message_reports_food_as_unaffected(self):
        self.profile("Aman")
        self.budget("Food", 1000)
        computed = fa.assess_purchase(self.pid, 2000.0, "headphones",
                                     opening_balance=self.opening)
        self.assertIn("No Shopping budget is set", computed["message"])
        self.assertIn("unaffected", computed["message"])
        self.assertIn("₹23,688.00", computed["message"])

    def test_handler_payload_keeps_the_budget_check_unset(self):
        self.profile("Aman")
        self.budget("Food", 1000)
        action = ih.handle_contract(
            contract("purchase_affordability", 1.0, {"amount": 2000.0,
                                                     "item_description": "headphones"}),
            self.pid, self.opening,
        )
        self.assertIsNone(action["affordable_by_budget"])
        self.assertIn("No Shopping budget has been set", action["budget_impact"])
        self.assertIn("unaffected", action["budget_impact"])
        self.assertNotIn("across this month", action["budget_impact"])


class TestBudgetedCategory(BudgetCategoryCase):
    """Scenarios 2 and 3 — the item's own category budget is the only cap."""

    def test_within_the_matching_budget_stays_affordable(self):
        self.profile("Bina")
        self.budget("Shopping", 5000)
        self.spend(1000.0, "T-shirt", "Shopping")  # 4,000 remaining

        computed = fa.assess_purchase(self.pid, 2000.0, "headphones",
                                     opening_balance=self.opening)
        self.assertTrue(computed["budget_configured"])
        self.assertTrue(computed["checks"]["by_budget"])
        self.assertEqual(computed["verdict"], "affordable")
        self.assertAlmostEqual(computed["budget"]["remaining"], 4000.0)

    def test_exceeding_the_matching_budget_is_a_caution(self):
        self.profile("Chirag")
        self.budget("Shopping", 1500)

        computed = fa.assess_purchase(self.pid, 2000.0, "headphones",
                                     opening_balance=self.opening)
        self.assertFalse(computed["checks"]["by_budget"])
        self.assertEqual(computed["verdict"], "caution")
        self.assertTrue(any("Shopping" in w for w in computed["warnings"]))

    def test_exhausted_matching_budget_is_reported_as_over(self):
        self.profile("Diya")
        self.budget("Shopping", 1000)
        self.spend(1400.0, "Jacket", "Shopping")

        computed = fa.assess_purchase(self.pid, 500.0, "headphones",
                                     opening_balance=self.opening)
        self.assertFalse(computed["checks"]["by_budget"])
        self.assertTrue(any("already over" in w for w in computed["warnings"]))


class TestCategoryIndependence(BudgetCategoryCase):
    """Scenarios 4 and 5 — budgets never leak between categories."""

    def test_purchase_only_affects_its_own_category_budget(self):
        self.profile("Eshan")
        self.budget("Food", 1000)
        self.budget("Entertainment", 2000)
        self.spend(200.0, "Tiffin", "Food")

        shopping = fa.assess_purchase(self.pid, 1500.0, "headphones",
                                     opening_balance=self.opening)
        food = fa.assess_purchase(self.pid, 1500.0, "groceries",
                                 opening_balance=self.opening)

        self.assertIsNone(shopping["checks"]["by_budget"])          # no Shopping budget
        self.assertEqual(shopping["verdict"], "affordable")
        self.assertFalse(food["checks"]["by_budget"])               # 800 left in Food
        self.assertEqual(food["verdict"], "caution")
        self.assertEqual({b["category"] for b in shopping["other_budgets"]},
                         {"Food", "Entertainment"})

    def test_no_budgets_at_all(self):
        self.profile("Farah")
        computed = fa.assess_purchase(self.pid, 2000.0, "headphones",
                                     opening_balance=self.opening)
        self.assertIsNone(computed["checks"]["by_budget"])
        self.assertEqual(computed["other_budgets"], [])
        self.assertEqual(computed["verdict"], "affordable")
        self.assertTrue(any("No budgets are set" in r for r in computed["reasons"]))

    def test_unaffordable_purchase_is_still_rejected_without_a_budget(self):
        self.profile("Gita", opening=500.0, minimum=0.0)
        computed = fa.assess_purchase(self.pid, 2000.0, "headphones",
                                     opening_balance=500.0)
        self.assertEqual(computed["verdict"], "not_recommended")
        self.assertFalse(computed["checks"]["by_balance"])


class TestExistingUtilisationPreserved(BudgetCategoryCase):
    """Scenario 6 — the Budgets page's own utilisation maths is untouched."""

    def test_category_and_aggregate_utilisation_still_match_the_manager(self):
        self.profile("Hari")
        self.budget("Food", 1000)
        self.budget("Shopping", 4000)
        self.spend(400.0, "Tiffin", "Food")
        self.spend(1000.0, "Shoes", "Shopping")

        overview = bm.get_budget_overview(self.pid, self.month)
        by_category = {s["category"]: s for s in overview["budgets"]}

        self.assertEqual(by_category["Food"]["spent"], 400.0)
        self.assertEqual(by_category["Food"]["remaining"], 600.0)
        self.assertEqual(by_category["Food"]["percentage"], 40.0)
        self.assertEqual(by_category["Shopping"]["percentage"], 25.0)
        self.assertEqual(overview["total_budget"], 5000.0)
        self.assertEqual(overview["total_spent"], 1400.0)
        self.assertEqual(overview["total_remaining"], 3600.0)
        self.assertAlmostEqual(overview["total_percentage"], 28.0)

        # The aggregate is never used as a limit: a 4,500 Shopping purchase is only
        # judged against Shopping's own 3,000 remaining.
        computed = fa.assess_purchase(self.pid, 4500.0, "headphones",
                                     opening_balance=self.opening)
        self.assertEqual(computed["category"], "Shopping")
        self.assertFalse(computed["checks"]["by_budget"])
        self.assertAlmostEqual(computed["budget"]["remaining"], 3000.0)

    def test_alert_thresholds_unchanged(self):
        self.profile("Ira")
        self.budget("Food", 1000)
        self.spend(800.0, "Tiffin", "Food")
        status = bm.get_budget_status(self.pid, bm.list_budgets(self.pid, self.month)[0])
        self.assertEqual(status["alert"], "warning")   # 80% ≥ 75%
        self.assertEqual(status["percentage"], 80.0)


class TestNarrationCannotDuplicateOrInventFindings(BudgetCategoryCase):
    def test_provider_words_never_replace_python_warnings(self):
        from unittest.mock import MagicMock

        from ai import ai_client
        from ai.provider_config import ProviderConfig

        self.profile("Kavya")
        self.budget("Food", 1000)
        computed = fa.assess_purchase(self.pid, 2000.0, "headphones",
                                     opening_balance=self.opening)

        fake = MagicMock()
        fake.generate_text.return_value = (
            '{"reply": "Go for it — no budget problem here.", '
            '"recommendations": ["it fits your numbers, enjoy it!", "Compare two models first."], '
            '"warnings": ["You have no Food budget to worry about"]}'
        )
        orch = ai_client.AIOrchestrator(config=ProviderConfig("t", "k", "http://x", "m"),
                                       client=fake)
        with patch("ai.ai_client.get_orchestrator", return_value=orch):
            action = ih.handle_contract(
                contract("purchase_affordability", 1.0, {"amount": 2000.0,
                                                         "item_description": "headphones"}),
                self.pid, self.opening,
            )

        self.assertEqual(action["warnings"], computed["warnings"])       # nothing invented
        self.assertEqual(action["verdict"], computed["verdict"])
        self.assertEqual(action["estimated_balance_after"], computed["balance_after"])
        # The restated recommendation is dropped (case/punctuation-insensitive), the
        # genuinely new one is kept.
        self.assertIn("Compare two models first.", action["recommendations"])
        self.assertEqual(
            sum("enjoy it" in r.lower() for r in action["recommendations"]), 1)


class TestAffordabilityIgnoresUnrelatedBudgetsEndToEnd(BudgetCategoryCase):
    def test_verdict_driven_by_balance_and_goals_not_food_budget(self):
        self.profile("Jai")
        self.budget("Food", 1000)
        goal_id, error = sm.create_goal(
            self.pid, "Laptop", 60000.0,
            (datetime.date.today() + datetime.timedelta(days=90)).isoformat())
        self.assertIsNone(error)

        computed = fa.assess_purchase(self.pid, 2000.0, "headphones",
                                     opening_balance=self.opening)
        # The goal (needs 60,000, only 23,688 would remain) is the only caution source.
        self.assertEqual(computed["verdict"], "caution")
        self.assertIsNone(computed["checks"]["by_budget"])
        self.assertFalse(computed["checks"]["by_savings_goals"])
        self.assertTrue(any("goal" in w.lower() for w in computed["warnings"]))


if __name__ == "__main__":
    unittest.main()
