"""Regression tests: several purchases in one affordability question.

Reported: "Can I buy a PlayStation which costs 50000 and a game that is 2000?" was
answered as a single ₹50,000 purchase — the second price was dropped, so the balance
math was wrong by ₹2,000.
"""

import json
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
from modules import budget_manager as bm
from modules import financial_analysis as fa
from modules import insights as ins
from modules import intent_handler as ih
from modules import purchase_parser as pp
from modules import question_router as qr
from modules import savings_manager as sm
from modules import transaction_manager as tm
from modules.ai_exceptions import AIKeyMissingError


def contract(intent, confidence=0.9, entities=None):
    return {"intent": intent, "confidence": confidence, "entities": entities or {},
            "reply": "", "clarification_question": None}


class TempCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_multi_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        self.assertTrue(init_db())
        no_ai = patch("ai.ai_client.get_orchestrator", side_effect=AIKeyMissingError())
        no_ai.start()
        self.addCleanup(no_ai.stop)
        self.month = ins.current_month_key()
        self.pid = self._profile("Aman", 25688.0, minimum=1000.0)

    def tearDown(self):
        Config.DATABASE_DIR, Config.DATABASE_FILE = self._orig
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _profile(self, name, opening, minimum=None, savings_target=None):
        return profiles.complete_onboarding({
            "name": name, "institution": "DU", "course": "CS", "no_fixed_income": False,
            "income_sources": [], "current_balance": opening, "savings_target": savings_target,
            "min_balance": minimum, "spending_priorities": None, "financial_goals": None,
            "top_categories": None, "csv_pref": "fresh",
        })

    def budget(self, pid, category, limit):
        _id, error = bm.create_budget(pid, f"{category} budget", category, float(limit),
                                      self.month)
        self.assertIsNone(error)

    def spend(self, pid, amount, desc, category, day="05"):
        _id, error = tm.create(pid, "expense", float(amount), desc, category,
                               f"{self.month}-{day}", "UPI")
        self.assertIsNone(error)


class TestItemExtraction(unittest.TestCase):
    """Every priced item is found; unrelated numbers never join the total."""

    def test_two_items_with_different_prices(self):
        items = pp.parse("Can I buy a PlayStation which costs 50000 and a game that is 2000?")
        self.assertEqual([(i["description"], i["amount"]) for i in items],
                         [("PlayStation", 50000.0), ("game", 2000.0)])
        self.assertEqual(sum(i["amount"] for i in items), 52000.0)

    def test_three_items_and_mixed_separators(self):
        items = pp.parse("Can I buy a phone for ₹15,000, a case for ₹500 and earbuds for ₹2,000?")
        self.assertEqual([i["amount"] for i in items], [15000.0, 500.0, 2000.0])
        self.assertEqual([i["description"] for i in items], ["phone", "case", "earbuds"])

    def test_comma_and_plus_separators(self):
        items = pp.parse("I want a laptop costing 60000 plus software worth 4000 and a bag 1000")
        self.assertEqual([i["amount"] for i in items], [60000.0, 4000.0, 1000.0])

    def test_trailing_total_is_not_assumed(self):
        """Neither the first nor the last number is treated as the total."""
        items = pp.parse("Can I afford a 3 month course for 8000 and books for 1500?")
        self.assertEqual([i["amount"] for i in items], [8000.0, 1500.0])
        self.assertNotIn(3.0, [i["amount"] for i in items])

    def test_dates_years_and_isodates_are_not_prices(self):
        self.assertEqual([i["amount"] for i in
                          pp.parse("Can I afford a PS5 that costs 45000 in December 2026?")],
                         [45000.0])
        self.assertEqual([i["amount"] for i in
                          pp.parse("Can I buy a bike for 95000 by 2027-03-01?")], [95000.0])
        self.assertEqual(pp.parse("Will I need a new phone in 2027?"), [])

    def test_quantities_percent_and_stated_balance_are_not_prices(self):
        self.assertEqual([i["amount"] for i in
                          pp.parse("Can I buy 2 monitors for 12000 each?")], [12000.0])
        items = pp.parse("Is a 60% off jacket worth ₹1,200 right now? my balance is 25000")
        self.assertEqual([i["amount"] for i in items], [1200.0])
        self.assertEqual(items[0]["description"], "jacket")

    def test_model_supplied_items_are_normalised_and_invalid_ones_dropped(self):
        from modules import ai_contracts

        validated = ai_contracts.validate_contract({
            "intent": "purchase_affordability", "confidence": 0.9,
            "entities": {"items": [{"description": "PlayStation", "amount": "50,000"},
                                   {"description": "junk", "amount": "abc"},
                                   {"amount": 2000}],
                         "amount": 50000},
        })
        self.assertEqual(validated["entities"]["amount"], 52000.0)
        self.assertEqual([i["description"] for i in validated["entities"]["items"]],
                         ["PlayStation", "this purchase"])

    def test_router_hands_items_and_total_to_the_handler(self):
        intent, entities = qr.detect(
            "Can I buy a PlayStation which costs 50000 and a game that is 2000?")
        self.assertEqual(intent, "purchase_affordability")
        self.assertEqual(entities["amount"], 52000.0)
        self.assertEqual(len(entities["items"]), 2)


class TestCombinedAssessment(TempCase):
    def test_two_purchases_use_the_combined_cost(self):
        computed = fa.assess_purchases(self.pid, [
            {"description": "PlayStation", "amount": 50000.0},
            {"description": "game", "amount": 2000.0},
        ])
        self.assertEqual(computed["total"], 52000.0)
        self.assertEqual(computed["current_balance"], 25688.0)
        self.assertEqual(computed["balance_after"], -26312.0)
        self.assertEqual(computed["verdict"], "not_recommended")
        self.assertFalse(computed["checks"]["by_balance"])
        self.assertIn("₹52,000.00", computed["message"])

    def test_items_affordable_only_together_fail_individually_ok(self):
        pid = self._profile("Nisha", 10000.0)
        single = fa.assess_purchases(pid, [{"description": "headphones", "amount": 6000.0}])
        both = fa.assess_purchases(pid, [{"description": "headphones", "amount": 6000.0},
                                         {"description": "speaker", "amount": 6000.0}])
        self.assertTrue(single["checks"]["by_balance"])
        self.assertFalse(both["checks"]["by_balance"])
        self.assertEqual(both["balance_after"], -2000.0)

    def test_minimum_balance_uses_the_combined_cost(self):
        pid = self._profile("Ravi", 5000.0, minimum=2000.0)
        computed = fa.assess_purchases(pid, [{"description": "shoes", "amount": 1500.0},
                                             {"description": "shirt", "amount": 1800.0}])
        self.assertEqual(computed["balance_after"], 1700.0)
        self.assertFalse(computed["checks"]["by_minimum_balance"])
        self.assertEqual(computed["verdict"], "not_recommended")
        self.assertIn("minimum balance", " ".join(computed["reasons"]))

    def test_savings_goal_checked_against_combined_cost(self):
        goal_id, error = sm.create_goal(self.pid, "Laptop", 30000.0)
        self.assertIsNone(error)
        computed = fa.assess_purchases(self.pid, [{"description": "headphones", "amount": 2000.0},
                                                  {"description": "game", "amount": 1000.0}])
        self.assertEqual(computed["balance_after"], 22688.0)
        self.assertFalse(computed["checks"]["by_savings_goals"])
        self.assertIn("these purchases", " ".join(computed["warnings"]))

    def test_message_lists_every_item(self):
        computed = fa.assess_purchases(self.pid, [{"description": "PlayStation", "amount": 30000.0},
                                                  {"description": "game", "amount": 2000.0}])
        self.assertIn("2 purchases totalling ₹32,000.00", computed["message"])
        self.assertIn("PlayStation ₹30,000.00", computed["message"])
        self.assertIn("game ₹2,000.00", computed["message"])


class TestPerCategoryBudgets(TempCase):
    def test_same_category_items_share_one_remaining_budget(self):
        self.budget(self.pid, "Shopping", 1000)
        self.spend(self.pid, 600.0, "T-shirt", "Shopping")          # 400 left

        ok_pair = fa.assess_purchases(self.pid, [{"description": "headphones", "amount": 200.0},
                                                 {"description": "shoes", "amount": 150.0}])
        over_pair = fa.assess_purchases(self.pid, [{"description": "headphones", "amount": 200.0},
                                                   {"description": "shoes", "amount": 400.0}])

        self.assertTrue(ok_pair["checks"]["by_budget"])             # 350 ≤ 400
        self.assertFalse(over_pair["checks"]["by_budget"])          # 600 > 400
        group = over_pair["budget_groups"][0]
        self.assertEqual(group["category"], "Shopping")
        self.assertEqual(group["subtotal"], 600.0)
        self.assertEqual(len(group["items"]), 2)
        self.assertIn("Shopping", " ".join(over_pair["warnings"]))

    def test_different_categories_never_share_limits(self):
        self.budget(self.pid, "Shopping", 500)                      # tiny Shopping budget
        self.budget(self.pid, "Entertainment", 10000)               # roomy Entertainment budget

        computed = fa.assess_purchases(self.pid, [
            {"description": "game", "amount": 2000.0},              # Entertainment
            {"description": "groceries", "amount": 300.0},          # Food — no budget set
        ])
        groups = {g["category"]: g for g in computed["budget_groups"]}
        self.assertTrue(groups["Entertainment"]["within_budget"])   # 2,000 ≤ 10,000
        self.assertIsNone(groups["Food"]["within_budget"])          # Food has no budget
        self.assertNotIn("Shopping", groups)                        # untouched category
        # True = a budget was applied and satisfied (None would mean none applied at all).
        self.assertTrue(computed["checks"]["by_budget"])
        self.assertIn("No Food budget has been set", " ".join(computed["reasons"]))
        # The ₹500 Shopping budget is never used to cap either of these items.
        self.assertNotIn("Shopping", " ".join(computed["warnings"]))

    def test_only_the_exceeded_category_is_reported(self):
        self.budget(self.pid, "Shopping", 1000)
        self.budget(self.pid, "Entertainment", 5000)
        computed = fa.assess_purchases(self.pid, [
            {"description": "headphones", "amount": 3000.0},        # Shopping: over 1,000
            {"description": "game", "amount": 1000.0},              # Entertainment: fine
        ])
        self.assertFalse(computed["checks"]["by_budget"])
        joined = " ".join(computed["warnings"])
        self.assertIn("Shopping", joined)
        self.assertNotIn("Entertainment budget", joined)
        self.assertEqual(computed["verdict"], "caution")

    def test_budget_impact_lists_every_category_separately(self):
        self.budget(self.pid, "Shopping", 1000)
        action = ih.handle_contract(
            contract("purchase_affordability", 1.0, {"items": [
                {"description": "headphones", "amount": 3000.0},
                {"description": "groceries", "amount": 500.0},
            ]}), self.pid, 25688.0,
        )
        self.assertIn("Shopping budget (headphones)", action["budget_impact"])
        self.assertIn("No Food budget has been set", action["budget_impact"])


class TestSingleItemUnchanged(TempCase):
    def test_one_item_behaves_exactly_as_before(self):
        legacy = fa.assess_purchase(self.pid, 2000.0, "headphones")
        grouped = fa.assess_purchases(self.pid, [{"description": "headphones", "amount": 2000.0}])
        self.assertEqual(legacy["total"], 2000.0)
        self.assertEqual(legacy["amount"], legacy["total"])
        self.assertEqual(legacy["category"], "Shopping")
        self.assertEqual(legacy["item"], "headphones")
        self.assertEqual(len(legacy["items"]), 1)
        self.assertEqual({k: legacy[k] for k in ("verdict", "balance_after", "checks", "warnings")},
                         {k: grouped[k] for k in ("verdict", "balance_after", "checks", "warnings")})

    def test_handler_still_works_without_items(self):
        action = ih.handle_contract(
            contract("purchase_affordability", 1.0, {"amount": 2000.0,
                                                     "item_description": "headphones"}),
            self.pid, 25688.0,
        )
        self.assertEqual(action["purchase_amount"], 2000.0)
        self.assertEqual(len(action["items"]), 1)

    def test_no_prices_at_all_asks_for_clarification(self):
        action = ih.handle_contract(contract("purchase_affordability", 0.6, {}),
                                    self.pid, 25688.0)
        self.assertEqual(action["action"], "clarify")


class TestChatPageShowsItemisedBreakdown(TempCase):
    def test_reported_question_renders_both_items_and_the_total(self):
        from ai import ai_client
        from ai.provider_config import ProviderConfig

        fake = MagicMock()
        fake.generate_text.side_effect = [
            json.dumps({"intent": "purchase_affordability", "confidence": 1.0,
                        "entities": {"amount": 50000, "item_description": "PlayStation"},
                        "reply": "", "clarification_question": None}),
            json.dumps({"reply": "Let me break that down for you.",
                        "recommendations": [], "warnings": []}),
        ]
        orch = ai_client.AIOrchestrator(config=ProviderConfig("t", "k", "http://x", "m"),
                                       client=fake)

        from streamlit.testing.v1 import AppTest

        with patch("ai.ai_client.get_orchestrator", return_value=orch):
            at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60)
            at.run()
            at.sidebar.selectbox[0].set_value("AI Finance Assistant").run()
            at.chat_input[0].set_value(
                "Can I buy a PlayStation which costs 50000 and a game that is 2000?").run()

        self.assertEqual([e.value for e in at.exception], [])
        message = at.session_state["ai_messages"][-1]
        self.assertEqual(message["extra"], "purchase_affordability")
        self.assertEqual(message["purchase_amount"], 52000.0)
        self.assertEqual([i["amount"] for i in message["items"]], [50000.0, 2000.0])

        rendered = "\n".join(m.value for m in at.markdown)
        self.assertIn("| Item | Amount | Category |", rendered)
        self.assertIn("| PlayStation | ₹50,000.00 | Other |", rendered)
        self.assertIn("| game | ₹2,000.00 | Entertainment |", rendered)
        self.assertIn("**Total**", rendered)
        self.assertIn("₹52,000.00", rendered)


if __name__ == "__main__":
    unittest.main()
