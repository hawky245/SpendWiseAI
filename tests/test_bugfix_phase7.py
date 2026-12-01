"""Regression tests for the Phase 7 AI-intelligence bugfix.

Reported: "Can I afford to buy headphones for ₹2,000?" and "How much can I
realistically save every month?" were answered with an all-time category
breakdown. Causes: affordability figures came back from the model (and a string
amount crashed it), savings questions had no capacity calculation at all, and the
generic spending intents happily captured both.
"""

import datetime
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from config import Config
from database.db import init_db
from database import profiles
from modules import ai_contracts
from modules import budget_manager as bm
from modules import financial_analysis as fa
from modules import insights as ins
from modules import intent_handler as ih
from modules import question_router as qr
from modules import savings_manager as sm
from modules import transaction_manager as tm
from modules.ai_exceptions import AIKeyMissingError


def contract(intent, confidence=0.9, entities=None, reply="", clarification=None):
    return {
        "intent": intent,
        "confidence": confidence,
        "entities": entities or {},
        "reply": reply,
        "clarification_question": clarification,
    }


class TempDatabaseCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_p7fix_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        self.assertTrue(init_db())
        # No unit test may reach the network: the assistant must work key-less.
        no_ai = patch("ai.ai_client.get_orchestrator", side_effect=AIKeyMissingError())
        no_ai.start()
        self.addCleanup(no_ai.stop)
        self.current = ins.current_month_key()
        self.past = self._months_back(2)
        self.past2 = self._months_back(3)
        self.profile_id = self._profile("Riya", current_balance=10000.0, min_balance=1000.0,
                                        savings_target=2000.0)

    @staticmethod
    def _months_back(n):
        today = datetime.date.today().replace(day=1)
        year, month = today.year, today.month - n
        while month <= 0:
            month += 12
            year -= 1
        return f"{year:04d}-{month:02d}"

    def _profile(self, name, current_balance, min_balance=None, savings_target=None):
        return profiles.complete_onboarding({
            "name": name, "institution": "DU", "course": "CS", "no_fixed_income": False,
            "income_sources": [], "current_balance": current_balance,
            "savings_target": savings_target, "min_balance": min_balance,
            "spending_priorities": None, "financial_goals": None, "top_categories": None,
            "csv_pref": "fresh",
        })

    def add(self, pid, type_, amount, desc, category, date, method="UPI"):
        txn_id, error = tm.create(pid, type_, amount, desc, category, date, method)
        self.assertIsNone(error)
        return txn_id

    def two_good_months(self, pid=None):
        """Two months averaging income 8000 / expenses 5000 → surplus 3000."""
        pid = pid or self.profile_id
        for month in (self.past, self.past2):
            self.add(pid, "income", 8000.0, "Job", "Part-time Job", f"{month}-05", "Bank Transfer")
            self.add(pid, "expense", 5000.0, "Living", "Food", f"{month}-20")
        return pid

    def tearDown(self):
        Config.DATABASE_DIR, Config.DATABASE_FILE = self._orig
        shutil.rmtree(self.tmpdir, ignore_errors=True)


class TestRouting(TempDatabaseCase):
    """Specific financial-advice questions must not be swallowed by spending intents."""

    def test_affordability_question_reaches_affordability_handler(self):
        action = ih.handle_contract(
            contract("analyze_spending", 0.9, {"category": "Shopping"}),
            self.profile_id, 10000.0,
            user_text="Can I afford to buy headphones for ₹2,000?",
        )
        self.assertEqual(action["action"], "purchase_affordability")
        self.assertEqual(action["purchase_amount"], 2000.0)
        self.assertNotIn("table", action)

    def test_savings_question_reaches_savings_handler(self):
        action = ih.handle_contract(
            contract("financial_advice", 0.8, {"topic": "saving"}),
            self.profile_id, 10000.0,
            user_text="How much can I realistically save every month?",
        )
        self.assertEqual(action["action"], "savings_capacity")
        self.assertIn("suggested_monthly", action)

    def test_category_question_still_reaches_category_handler(self):
        action = ih.handle_contract(
            contract("analyze_spending", 0.9, {"category": "Food"}),
            self.profile_id, 10000.0,
            user_text="How much did I spend on food this month?",
        )
        self.assertEqual(action["action"], "spending_report")

    def test_transaction_statement_is_never_rerouted(self):
        action = ih.handle_contract(
            contract("parse_transaction", 0.95,
                     {"type": "expense", "amount": 2000.0, "description": "Headphones",
                      "category": "Shopping", "date": "2026-11-01", "payment_method": "UPI"}),
            self.profile_id, 10000.0,
            user_text="I spent 2000 on headphones",
        )
        self.assertEqual(action["action"], "propose_transaction")

    def test_router_extracts_amount_from_the_users_own_words(self):
        intent, entities = qr.detect("Can I spend ₹5,000 on a new phone?")
        self.assertEqual(intent, "purchase_affordability")
        self.assertEqual(entities["amount"], 5000.0)
        self.assertIn("phone", entities["item_description"])


class TestAffordabilityAnalysis(TempDatabaseCase):
    def test_sufficient_balance_is_affordable(self):
        self.two_good_months()
        computed = fa.assess_purchase(self.profile_id, 1000.0, "headphones")
        self.assertEqual(computed["verdict"], "affordable")
        self.assertEqual(computed["balance_after"], computed["current_balance"] - 1000.0)
        self.assertTrue(computed["checks"]["by_balance"])
        self.assertTrue(computed["checks"]["by_minimum_balance"])

    def test_insufficient_balance_is_not_recommended(self):
        self.two_good_months()
        balance = fa.assess_purchase(self.profile_id, 1.0, "x")["current_balance"]
        computed = fa.assess_purchase(self.profile_id, balance + 500.0, "a new phone")
        self.assertEqual(computed["verdict"], "not_recommended")
        self.assertFalse(computed["checks"]["by_balance"])
        self.assertLess(computed["balance_after"], 0)
        self.assertIn("deficit", computed["message"].lower() + " ".join(computed["reasons"]).lower())

    def test_minimum_balance_floor_is_respected(self):
        self.two_good_months()
        # Balance is 10,000 + 16,000 - 10,000 = 16,000; paying 15,500 leaves 500,
        # which is under the 1,000 minimum recorded during onboarding.
        computed = fa.assess_purchase(self.profile_id, 15500.0, "a tablet")
        self.assertEqual(computed["verdict"], "not_recommended")
        self.assertTrue(computed["checks"]["by_balance"])
        self.assertFalse(computed["checks"]["by_minimum_balance"])
        self.assertIn("minimum balance", " ".join(computed["reasons"]))

    def test_savings_goal_affects_the_verdict(self):
        self.two_good_months()
        goal_id, error = sm.create_goal(self.profile_id, "Laptop", 60000.0)
        self.assertIsNone(error)
        # Balance 23,000 → purchase of 18,000 leaves 5,000, short of the 60,000 goal.
        computed = fa.assess_purchase(self.profile_id, 18000.0, "a gaming PC",
                                     opening_balance=23000.0)
        self.assertFalse(computed["checks"]["by_savings_goals"])
        self.assertIn(computed["verdict"], ("caution", "not_recommended"))
        self.assertTrue(any("goal" in w.lower() for w in computed["warnings"]))

    def test_remaining_budget_of_the_items_category_is_considered(self):
        self.two_good_months()
        _bid, error = bm.create_budget(self.profile_id, "Shopping budget", "Shopping",
                                       2000.0, self.current)
        self.assertIsNone(error)
        self.add(self.profile_id, "expense", 1500.0, "Shoes", "Shopping", f"{self.current}-03")
        computed = fa.assess_purchase(self.profile_id, 2000.0, "headphones")
        self.assertEqual(computed["category"], "Shopping")
        self.assertFalse(computed["checks"]["by_budget"])
        self.assertEqual(computed["verdict"], "caution")
        self.assertTrue(any("Shopping" in w for w in computed["warnings"]))

    def test_uses_monthly_figures_not_all_time_totals(self):
        self.two_good_months()
        computed = fa.assess_purchase(self.profile_id, 4000.0, "a console")
        self.assertAlmostEqual(computed["surplus"]["avg_net"], 3000.0)
        # 4,000 is affordable by balance but exceeds a typical month's surplus.
        self.assertTrue(computed["checks"]["by_balance"])
        self.assertFalse(computed["checks"]["by_monthly_surplus"])
        self.assertEqual(computed["verdict"], "caution")


class TestSavingsCapacityAnalysis(TempDatabaseCase):
    def test_positive_surplus_suggests_the_monthly_average(self):
        self.two_good_months()
        computed = fa.savings_capacity(self.profile_id)
        self.assertEqual(computed["verdict"], "surplus")
        self.assertEqual(computed["suggested_monthly"], 3000.0)
        self.assertEqual(computed["surplus"]["months_used"], 2)
        self.assertIn("3,000.00", computed["message"])

    def test_suggestion_rounds_down_and_excludes_transfers(self):
        for month in (self.past, self.past2):
            self.add(self.profile_id, "income", 8050.0, "Job", "Part-time Job",
                     f"{month}-05", "Bank Transfer")
            self.add(self.profile_id, "expense", 4900.0, "Living", "Food", f"{month}-20")
            self.add(self.profile_id, "transfer", 2000.0, "To savings", "Transfer",
                     f"{month}-25", "Bank Transfer")
        computed = fa.savings_capacity(self.profile_id)
        self.assertAlmostEqual(computed["surplus"]["avg_net"], 3150.0)  # transfers ignored
        self.assertEqual(computed["suggested_monthly"], 3100.0)  # rounded down to ₹100

    def test_negative_cash_flow_suggests_nothing(self):
        for month in (self.past, self.past2):
            self.add(self.profile_id, "income", 3000.0, "Job", "Part-time Job",
                     f"{month}-05", "Bank Transfer")
            self.add(self.profile_id, "expense", 5000.0, "Living", "Food", f"{month}-20")
        computed = fa.savings_capacity(self.profile_id)
        self.assertEqual(computed["verdict"], "negative_cash_flow")
        self.assertEqual(computed["suggested_monthly"], 0.0)
        self.assertIn("₹0", computed["message"])
        self.assertTrue(any("more than you earn" in w for w in computed["warnings"]))

    def test_insufficient_history_refuses_to_guess(self):
        self.add(self.profile_id, "income", 8000.0, "Job", "Part-time Job",
                 f"{self.past}-05", "Bank Transfer")
        self.add(self.profile_id, "expense", 5000.0, "Living", "Food", f"{self.past}-20")
        computed = fa.savings_capacity(self.profile_id)
        self.assertEqual(computed["verdict"], "insufficient_data")
        self.assertIsNone(computed["suggested_monthly"])
        self.assertIn("enough history", computed["message"].lower())

    def test_min_balance_floor_caps_the_suggestion(self):
        # A 1,500 average surplus, but only 1,000 of the balance sits above the
        # 11,000 minimum the user asked to protect.
        pid = self._profile("Deepak", current_balance=9000.0, min_balance=11000.0)
        for month in (self.past, self.past2):
            self.add(pid, "income", 8000.0, "Job", "Part-time Job", f"{month}-05", "Bank Transfer")
            self.add(pid, "expense", 6500.0, "Living", "Food", f"{month}-20")
        computed = fa.savings_capacity(pid)
        self.assertEqual(computed["verdict"], "surplus")
        self.assertAlmostEqual(computed["surplus"]["avg_net"], 1500.0)
        self.assertEqual(computed["suggested_monthly"], 1000.0)
        self.assertLess(computed["suggested_monthly"], computed["surplus"]["avg_net"])
        self.assertTrue(any("minimum" in w.lower() or "floor" in w.lower()
                            for w in computed["warnings"]))

    def test_current_partial_month_is_not_average_in(self):
        self.two_good_months()
        self.add(self.profile_id, "expense", 9000.0, "Festive splurge", "Shopping",
                 f"{self.current}-01")
        computed = fa.savings_capacity(self.profile_id)
        self.assertEqual(computed["surplus"]["month_keys"], [self.past, self.past2])
        self.assertAlmostEqual(computed["surplus"]["avg_net"], 3000.0)


class TestHandlerContracts(TempDatabaseCase):
    def test_string_amount_no_longer_crashes_the_handler(self):
        """The reported crash: the model echoed amount as '2000'."""
        self.two_good_months()
        action = ih.handle_contract(
            contract("purchase_affordability", 1.0, {"amount": "2000",
                                                     "item_description": "headphones"}),
            self.profile_id, 10000.0,
        )
        self.assertEqual(action["action"], "purchase_affordability")
        self.assertEqual(action["purchase_amount"], 2000.0)
        self.assertNotEqual(action["message"], "")

    def test_missing_amount_still_clarifies(self):
        action = ih.handle_contract(
            contract("purchase_affordability", 0.6, {"amount": None},
                     clarification="How much does it cost?"),
            self.profile_id, 10000.0,
        )
        self.assertEqual(action["action"], "clarify")

    def test_contract_coerces_currency_strings(self):
        validated = ai_contracts.validate_contract(
            {"intent": "purchase_affordability", "confidence": 0.9,
             "entities": {"amount": "₹2,000", "item_description": "headphones"}}
        )
        self.assertEqual(validated["entities"]["amount"], 2000.0)

    def test_savings_capacity_intent_validates(self):
        validated = ai_contracts.validate_contract(
            {"intent": "savings_capacity", "confidence": 0.9, "entities": {}}
        )
        self.assertEqual(validated["intent"], "savings_capacity")

    def test_works_with_no_provider_at_all(self):
        self.two_good_months()
        afford = ih.handle_contract(
            contract("purchase_affordability", 1.0, {"amount": 1000.0,
                                                     "item_description": "headphones"}),
            self.profile_id, 10000.0,
        )
        save = ih.handle_contract(contract("savings_capacity", 1.0, {}),
                                  self.profile_id, 10000.0)
        self.assertEqual(afford["action"], "purchase_affordability")
        self.assertIn("Affordable", afford["message"])
        self.assertEqual(save["action"], "savings_capacity")
        self.assertIn("3,000.00", save["message"])

    def test_provider_cannot_change_the_computed_figures(self):
        """The model narrates; a lying narration must not alter any number."""
        self.two_good_months()
        fake = MagicMock()
        fake.generate_text.return_value = (
            '{"reply": "Sure, go ahead!", "recommendations": ["Buy two"], '
            '"warnings": ["made up"]}'
        )
        from ai import ai_client
        from ai.provider_config import ProviderConfig

        orch = ai_client.AIOrchestrator(config=ProviderConfig("t", "k", "http://x", "m"),
                                       client=fake)
        with patch("ai.ai_client.get_orchestrator", return_value=orch):
            action = ih.handle_contract(
                contract("purchase_affordability", 1.0, {"amount": 2000.0,
                                                         "item_description": "headphones"}),
                self.profile_id, 10000.0,
            )
        computed = fa.assess_purchase(self.profile_id, 2000.0, "headphones")
        self.assertEqual(action["estimated_balance_after"], computed["balance_after"])
        self.assertEqual(action["verdict"], computed["verdict"])
        self.assertEqual(action["verdict_label"], computed["verdict_label"])
        self.assertEqual(action["figures_from"], "python")
        # Every reason/figure in the payload still matches Python's analysis.
        self.assertEqual(action["reasons"], computed["reasons"])

    def test_advice_intents_never_write_to_the_ledger(self):
        self.two_good_months()
        before = len(tm.list_for_profile(self.profile_id))
        ih.handle_contract(contract("purchase_affordability", 1.0,
                                    {"amount": 2000.0, "item_description": "x"}),
                           self.profile_id, 10000.0)
        ih.handle_contract(contract("savings_capacity", 1.0, {}),
                           self.profile_id, 10000.0)
        self.assertEqual(len(tm.list_for_profile(self.profile_id)), before)


class TestMessageQuality(TempDatabaseCase):
    def test_affordability_answer_leads_with_the_verdict(self):
        self.two_good_months()
        action = ih.handle_contract(
            contract("purchase_affordability", 1.0, {"amount": 2000.0,
                                                     "item_description": "headphones"}),
            self.profile_id, 10000.0,
        )
        self.assertTrue(action["message"].startswith(("Affordable", "Affordable with caution",
                                                      "Not recommended")))
        self.assertNotIn("Breakdown:", action["message"])

    def test_savings_answer_names_the_months_it_used(self):
        self.two_good_months()
        action = ih.handle_contract(contract("savings_capacity", 1.0, {}),
                                    self.profile_id, 10000.0)
        self.assertIn(self.past, action["month_keys"])
        self.assertNotIn(self.current, action["month_keys"])


if __name__ == "__main__":
    unittest.main()
