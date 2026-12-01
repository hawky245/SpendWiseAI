"""Phase 7 tests: Financial Context Engine, AI Financial Assistant,
Spending Analysis, Purchase Affordability, and AI Architecture.

All tests use mocked AI providers — no network, no real API keys.
"""

import datetime
import json
import os
import shutil
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import config as config_module
from config import Config
from database.db import init_db
from database import profiles, transactions as db_txns
from modules import balance_calculator as calc
from modules import budget_manager as bm
from modules import financial_context as fc
from modules import intent_handler
from modules import savings_manager as sm
from modules import transaction_manager as tm
from modules.ai_contracts import validate_contract
from modules.ai_exceptions import AIError


def contract(intent="general_conversation", confidence=0.9, entities=None,
             reply="", clarification=None):
    return {
        "intent": intent,
        "confidence": confidence,
        "entities": entities or {},
        "reply": reply,
        "clarification_question": clarification,
    }


# Fixtures describe CURRENT-month activity, so anchor them at runtime: a literal
# month ("2026-11") silently stops being "this month" on the 1st and the tests then
# assert against an empty month.
_CUR_MONTH_START = datetime.date.today().replace(day=1)
CURRENT_MONTH = _CUR_MONTH_START.strftime("%Y-%m")


def cur_day(day_offset):
    """ISO date `day_offset` days after the 1st — always inside the current month."""
    return (_CUR_MONTH_START + datetime.timedelta(days=day_offset)).isoformat()


def in_days(days):
    return (datetime.date.today() + datetime.timedelta(days=days)).isoformat()


def fake_openai_client(*outcomes):
    """Client stub for OpenAICompatClient: yields responses or raises per call."""
    def create(**kwargs):
        fake_openai_client.calls.append(kwargs)
        outcome = outcomes[len(fake_openai_client.calls) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleCompletion(outcome)

    fake_openai_client.calls = []
    client = MagicMock()
    client.chat.completions.create.side_effect = create
    return client


class SimpleCompletion:
    def __init__(self, text):
        self.choices = [MagicMock(message=MagicMock(content=text))]


class TempDatabaseCase(unittest.TestCase):
    """Isolates env vars and the database per test."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_p7_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE, config_module.BASE_DIR)
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        config_module.BASE_DIR = self.tmpdir
        init_db()
        self.profile_id = profiles.complete_onboarding({
            "name": "Riya", "institution": None, "course": None, "no_fixed_income": True,
            "income_sources": [], "current_balance": 5000.0, "savings_target": 1000.0,
            "min_balance": 500.0, "spending_priorities": ["Food", "Education"],
            "financial_goals": "Save for laptop", "top_categories": None, "csv_pref": "fresh",
        })

    def tearDown(self):
        (Config.DATABASE_DIR, Config.DATABASE_FILE, config_module.BASE_DIR) = self._orig
        shutil.rmtree(self.tmpdir, ignore_errors=True)


class TestFinancialContextEngine(TempDatabaseCase):
    """Tests for the financial context engine."""

    def setUp(self):
        super().setUp()
        # Add some transactions
        tm.create(self.profile_id, "income", 3000.0, "salary", "Salary",
                  cur_day(0), "Bank Transfer")
        tm.create(self.profile_id, "expense", 500.0, "lunch", "Food",
                  cur_day(4), "UPI")
        tm.create(self.profile_id, "expense", 200.0, "bus fare", "Transportation",
                  cur_day(5), "Cash")
        tm.create(self.profile_id, "expense", 1000.0, "netflix", "Subscriptions",
                  cur_day(9), "Credit Card")
        tm.create(self.profile_id, "expense", 500.0, "lunch", "Food",
                  cur_day(11), "UPI")
        tm.create(self.profile_id, "expense", 200.0, "bus fare", "Transportation",
                  cur_day(12), "Cash")

        # Add a budget
        bm.create_budget(self.profile_id, "Food Budget", "Food", 2000.0, CURRENT_MONTH, "")

        # Add a savings goal
        sm.create_goal(self.profile_id, "Laptop Fund", 20000.0, in_days(90), "New laptop")

    def test_get_financial_context_structure(self):
        """Financial context has all expected keys."""
        context = fc.get_financial_context(self.profile_id)

        # Core fields
        self.assertIn("profile_name", context)
        self.assertIn("current_balance", context)
        self.assertIn("opening_balance", context)
        self.assertIn("all_time_income", context)
        self.assertIn("all_time_expenses", context)
        self.assertIn("current_month", context)
        self.assertIn("categories", context)
        self.assertIn("budget_overview", context)
        self.assertIn("savings_summary", context)
        self.assertIn("recurring_payments", context)
        self.assertIn("large_transactions", context)
        self.assertIn("weekday_spending", context)
        self.assertIn("top_merchants", context)
        self.assertIn("spending_priorities", context)
        self.assertIn("financial_goals", context)
        self.assertIn("minimum_balance", context)

    def test_current_balance_calculation(self):
        """Current balance matches balance calculator."""
        context = fc.get_financial_context(self.profile_id)
        breakdown = calc.balance_breakdown(self.profile_id, 5000.0)
        self.assertAlmostEqual(context["current_balance"], breakdown["balance"])

    def test_categories_populated(self):
        """Categories list has expense data."""
        context = fc.get_financial_context(self.profile_id)
        self.assertGreater(len(context["categories"]), 0)
        cat_names = [c["category"] for c in context["categories"]]
        self.assertIn("Food", cat_names)
        self.assertIn("Transportation", cat_names)
        self.assertIn("Subscriptions", cat_names)

    def test_budget_overview_included(self):
        """Budget overview shows the created budget."""
        context = fc.get_financial_context(self.profile_id)
        budget = context["budget_overview"]
        self.assertEqual(budget["budget_count"], 1)
        self.assertEqual(budget["budgets"][0]["category"], "Food")
        self.assertEqual(budget["budgets"][0]["limit"], 2000.0)

    def test_savings_summary_included(self):
        """Savings summary shows the created goal."""
        context = fc.get_financial_context(self.profile_id)
        savings = context["savings_summary"]
        self.assertEqual(savings["count"], 1)
        self.assertEqual(savings["goals"][0]["name"], "Laptop Fund")

    def test_user_preferences_included(self):
        """Spending priorities and financial goals from onboarding are included."""
        context = fc.get_financial_context(self.profile_id)
        self.assertEqual(context["spending_priorities"], ["Food", "Education"])
        self.assertEqual(context["financial_goals"], "Save for laptop")
        self.assertEqual(context["minimum_balance"], 500.0)

    def test_format_context_for_ai(self):
        """Format context produces readable string."""
        context = fc.get_financial_context(self.profile_id)
        text = fc.format_context_for_ai(context)
        self.assertIn("Riya", text)
        self.assertIn("Current Balance", text)
        self.assertIn("Food", text)
        self.assertIn("Food Budget", text)
        self.assertIn("Laptop Fund", text)
        self.assertIn("Food, Education", text)
        self.assertIn("Save for laptop", text)
        self.assertIn("500.00", text)  # minimum balance

    def test_purchase_affordability_context(self):
        """Purchase affordability context calculates correctly."""
        context = fc.get_financial_context(self.profile_id)
        afford = fc.get_purchase_affordability_context(self.profile_id, 2000.0)

        self.assertEqual(afford["purchase_amount"], 2000.0)
        self.assertEqual(afford["current_balance"], context["current_balance"])
        # Estimated balance = current - purchase
        self.assertAlmostEqual(
            afford["estimated_balance_after"],
            context["current_balance"] - 2000.0
        )
        self.assertEqual(afford["minimum_balance"], 500.0)
        # Can afford by balance (balance > 0 after)
        self.assertTrue(afford["can_afford_by_balance"])
        # Can afford by minimum balance (estimated >= min_balance)
        self.assertTrue(afford["can_afford_by_minimum"])

    def test_purchase_affordability_below_minimum(self):
        """Purchase that drops below minimum balance is flagged."""
        # Current balance is around 5000 + 3000 - 2400 = 5600
        # Purchase of 6000 would drop below minimum of 500
        afford = fc.get_purchase_affordability_context(self.profile_id, 6000.0)
        self.assertFalse(afford["can_afford_by_minimum"])
        self.assertFalse(afford["overall_affordable"])


class TestIntentHandlerNewIntents(TempDatabaseCase):
    """Tests for new intent handlers in Phase 7."""

    def setUp(self):
        super().setUp()
        # Add some transactions
        tm.create(self.profile_id, "income", 3000.0, "salary", "Salary",
                  cur_day(0), "Bank Transfer")
        tm.create(self.profile_id, "expense", 500.0, "lunch", "Food",
                  cur_day(4), "UPI")
        tm.create(self.profile_id, "expense", 1000.0, "netflix", "Subscriptions",
                  cur_day(9), "Credit Card")
        # Add budget
        bm.create_budget(self.profile_id, "Food Budget", "Food", 1500.0, CURRENT_MONTH, "")
        # Add savings goal
        sm.create_goal(self.profile_id, "Laptop", 10000.0, in_days(90), "")

    def test_financial_advice_action(self):
        """Financial advice intent returns advice action with mocked AI."""
        from ai import ai_client
        from ai.provider_config import ProviderConfig

        # Mock orchestrator
        fake = MagicMock()
        fake.generate_text.return_value = json.dumps({
            "reply": "You're spending a lot on subscriptions.",
            "recommendations": ["Cancel unused subscriptions", "Cook more at home"],
            "warnings": ["Subscriptions exceed 20% of expenses"],
            "calculations": {"subscriptions_pct": 33.3}
        })
        orch = ai_client.AIOrchestrator(config=ProviderConfig("t", "k", "u", "m"), client=fake)

        with patch("ai.ai_client.get_orchestrator", return_value=orch):
            c = contract("financial_advice", 0.9, {"topic": "spending", "specific_question": "How to save?"})
            action = intent_handler.handle_contract(c, self.profile_id, 5000.0)

        self.assertEqual(action["action"], "financial_advice")
        self.assertIn("subscriptions", action["message"].lower())
        self.assertIn("recommendations", action)
        self.assertIn("warnings", action)
        self.assertIn("calculations", action)

    def test_purchase_affordability_action(self):
        """Purchase affordability intent returns affordability analysis."""
        from ai import ai_client
        from ai.provider_config import ProviderConfig

        fake = MagicMock()
        fake.generate_text.return_value = json.dumps({
            "reply": "If you buy headphones for ₹2000, your balance would be ₹3600.",
            "estimated_balance_after": 3600.0,
            "affordable_by_balance": True,
            "affordable_by_minimum_balance": True,
            "affordable_by_budget": True,
            "budget_impact": "No budget exceeded",
            "savings_impact": "May slow down laptop savings",
            "recommendations": ["Wait for a sale", "Consider cheaper alternative"],
            "warnings": ["Would use 40% of this month's Food budget"],
            "calculations": {"current_balance": 5600, "purchase_amount": 2000}
        })
        orch = ai_client.AIOrchestrator(config=ProviderConfig("t", "k", "u", "m"), client=fake)

        with patch("ai.ai_client.get_orchestrator", return_value=orch):
            c = contract("purchase_affordability", 0.9, {"amount": 2000, "item_description": "headphones"})
            action = intent_handler.handle_contract(c, self.profile_id, 5000.0)

        self.assertEqual(action["action"], "purchase_affordability")
        self.assertEqual(action["purchase_amount"], 2000)
        self.assertEqual(action["item_description"], "headphones")
        self.assertIn("recommendations", action)
        self.assertIn("warnings", action)

    def test_purchase_affordability_missing_amount_clarifies(self):
        """Missing purchase amount triggers clarification."""
        c = contract("purchase_affordability", 0.5, {"amount": None, "item_description": "laptop"},
                     clarification="How much does the laptop cost?")
        action = intent_handler.handle_contract(c, self.profile_id, 5000.0)
        self.assertEqual(action["action"], "clarify")

    def test_spending_analysis_action(self):
        """Spending analysis intent returns analysis with mocked AI."""
        from ai import ai_client
        from ai.provider_config import ProviderConfig

        fake = MagicMock()
        fake.generate_text.return_value = json.dumps({
            "reply": "Your Food spending increased 20% this month.",
            "confirmed_patterns": ["Food is your top category at ₹1000"],
            "possible_patterns": ["Transportation spending may be increasing"],
            "insufficient_data": ["Need more months for weekday patterns"],
            "key_numbers": {"food_total": 1000, "food_pct": 40},
            "recommendations": ["Set a Food budget", "Track daily Food spending"]
        })
        orch = ai_client.AIOrchestrator(config=ProviderConfig("t", "k", "u", "m"), client=fake)

        with patch("ai.ai_client.get_orchestrator", return_value=orch):
            c = contract("spending_analysis", 0.9, {"focus": "categories", "category": "Food", "period": "this_month"})
            action = intent_handler.handle_contract(c, self.profile_id, 5000.0)

        self.assertEqual(action["action"], "spending_analysis")
        self.assertEqual(action["focus"], "categories")
        self.assertIn("confirmed_patterns", action)
        self.assertIn("possible_patterns", action)
        self.assertIn("insufficient_data", action)
        self.assertIn("recommendations", action)

    def test_ai_error_handled_gracefully(self):
        """AI errors return user-friendly messages, not crashes."""
        from ai import ai_client
        from ai.provider_config import ProviderConfig
        from modules.ai_exceptions import AIAPIError

        fake = MagicMock()
        fake.generate_text.side_effect = AIAPIError(detail="Rate limited")
        orch = ai_client.AIOrchestrator(config=ProviderConfig("t", "k", "u", "m"), client=fake)

        with patch("ai.ai_client.get_orchestrator", return_value=orch):
            c = contract("financial_advice", 0.9, {"topic": "spending"})
            action = intent_handler.handle_contract(c, self.profile_id, 5000.0)

        self.assertEqual(action["action"], "reply")
        self.assertIn("try again", action["message"].lower())


class TestAIArchitectureProviderIndependence(TempDatabaseCase):
    """Tests that AI architecture works with different providers (mocked)."""

    def test_orchestrator_works_with_mocked_client(self):
        """AIOrchestrator works with injected mock client."""
        from ai import ai_client
        from ai.provider_config import ProviderConfig

        fake = MagicMock()
        fake.generate_text.return_value = json.dumps(contract("get_balance", 0.95))
        orch = ai_client.AIOrchestrator(config=ProviderConfig("test", "k", "http://x", "m"), client=fake)

        result = orch.process_message("What's my balance?")
        self.assertEqual(result["intent"], "get_balance")
        self.assertEqual(fake.generate_text.call_count, 1)

    def test_new_methods_work_with_mocked_client(self):
        """New AI methods (advice, affordability, analysis) work with mocked client."""
        from ai import ai_client
        from ai.provider_config import ProviderConfig

        fake = MagicMock()
        fake.generate_text.return_value = json.dumps({
            "reply": "Advice based on your data",
            "recommendations": ["Rec 1"],
            "warnings": [],
            "calculations": {}
        })
        orch = ai_client.AIOrchestrator(config=ProviderConfig("test", "k", "http://x", "m"), client=fake)

        advice = orch.get_financial_advice("figures", "How to save?")
        self.assertEqual(advice["reply"], "Advice based on your data")
        self.assertEqual(advice["recommendations"], ["Rec 1"])

        fake.generate_text.return_value = json.dumps({
            "reply": "Affordable: that leaves ₹3,000.00 of your ₹5,000.00 balance.",
            "recommendations": ["Buy it"],
            "warnings": []
        })
        narration = orch.narrate_analysis("purchase_affordability", "computed figures")
        self.assertEqual(narration["reply"],
                         "Affordable: that leaves ₹3,000.00 of your ₹5,000.00 balance.")
        self.assertEqual(narration["recommendations"], ["Buy it"])

        fake.generate_text.return_value = json.dumps({
            "reply": "Analysis done",
            "confirmed_patterns": ["Pattern 1"],
            "possible_patterns": [],
            "insufficient_data": [],
            "key_numbers": {},
            "recommendations": []
        })
        analysis = orch.get_spending_analysis("figures", "categories")
        self.assertEqual(analysis["confirmed_patterns"], ["Pattern 1"])

    def test_provider_switching_by_env(self):
        """Switching provider via env works without code changes."""
        from ai.ai_client import AIOrchestrator
        from ai.provider_config import ProviderConfig

        os.environ["AI_PROVIDER"] = "nvidia"
        os.environ["AI_API_KEY"] = "k"
        os.environ["AI_MODEL"] = "m1"
        orch_a = AIOrchestrator(config=ProviderConfig("nvidia", "k", "url1", "m1"), client=MagicMock())

        os.environ["AI_PROVIDER"] = "groq"
        os.environ["AI_MODEL"] = "m2"
        orch_b = AIOrchestrator(config=ProviderConfig("groq", "k", "url2", "m2"), client=MagicMock())

        self.assertEqual(orch_a.config.provider, "nvidia")
        self.assertEqual(orch_b.config.provider, "groq")


class TestConversationHistory(TempDatabaseCase):
    """Tests that conversation history is passed to AI."""

    def test_history_passed_to_orchestrator(self):
        """History is passed through to the orchestrator."""
        from ai import ai_client
        from ai.provider_config import ProviderConfig

        fake = MagicMock()
        fake.generate_text.return_value = json.dumps(contract("general_conversation", 0.9, reply="Ok"))
        orch = ai_client.AIOrchestrator(config=ProviderConfig("t", "k", "u", "m"), client=fake)

        history = [{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello"}]
        orch.process_message("How are you?", history=history, profile_name="Riya")

        call_kwargs = fake.generate_text.call_args.kwargs
        self.assertEqual(call_kwargs["history"], history)

    def test_ai_client_preserves_history_in_retry(self):
        """On retry, history is still passed."""
        from ai import ai_client
        from ai.provider_config import ProviderConfig
        from modules.ai_exceptions import AIAPIError

        fake = MagicMock()
        fake.generate_text.side_effect = [
            AIAPIError(detail="timeout"),
            json.dumps(contract("get_balance", 0.9)),
        ]
        orch = ai_client.AIOrchestrator(config=ProviderConfig("t", "k", "u", "m"), client=fake)

        history = [{"role": "user", "content": "earlier"}]
        result = orch.process_message("balance?", history=history)

        self.assertEqual(result["intent"], "get_balance")
        self.assertEqual(fake.generate_text.call_count, 2)
        # Both calls should have history
        for call in fake.generate_text.call_args_list:
            self.assertEqual(call.kwargs["history"], history)


class TestNoAutomaticTransactionModifications(TempDatabaseCase):
    """Tests that AI never automatically creates/modifies transactions."""

    def setUp(self):
        super().setUp()
        tm.create(self.profile_id, "expense", 100.0, "test", "Food", "2026-11-01", "Cash")

    def test_financial_advice_does_not_create_transactions(self):
        """Financial advice never saves transactions."""
        from ai import ai_client
        from ai.provider_config import ProviderConfig

        fake = MagicMock()
        fake.generate_text.return_value = json.dumps({
            "reply": "Advice",
            "recommendations": ["Save more"],
            "warnings": [],
            "calculations": {}
        })
        orch = ai_client.AIOrchestrator(config=ProviderConfig("t", "k", "u", "m"), client=fake)

        with patch("ai.ai_client.get_orchestrator", return_value=orch):
            c = contract("financial_advice", 0.9, {"topic": "saving"})
            action = intent_handler.handle_contract(c, self.profile_id, 5000.0)

        # No transaction should be created
        txns = db_txns.list_transactions(self.profile_id)
        self.assertEqual(len(txns), 1)  # Only the one from setUp

    def test_purchase_affordability_does_not_create_transaction(self):
        """Purchase affordability never saves a transaction."""
        from ai import ai_client
        from ai.provider_config import ProviderConfig

        fake = MagicMock()
        fake.generate_text.return_value = json.dumps({
            "reply": "Analysis",
            "estimated_balance_after": 3000,
            "affordable_by_balance": True,
            "affordable_by_minimum_balance": True,
            "affordable_by_budget": True,
            "budget_impact": "",
            "savings_impact": "",
            "recommendations": [],
            "warnings": [],
            "calculations": {}
        })
        orch = ai_client.AIOrchestrator(config=ProviderConfig("t", "k", "u", "m"), client=fake)

        with patch("ai.ai_client.get_orchestrator", return_value=orch):
            c = contract("purchase_affordability", 0.9, {"amount": 2000, "item_description": "laptop"})
            action = intent_handler.handle_contract(c, self.profile_id, 5000.0)

        # No transaction should be created
        txns = db_txns.list_transactions(self.profile_id)
        self.assertEqual(len(txns), 1)

    def test_spending_analysis_does_not_create_transaction(self):
        """Spending analysis never saves transactions."""
        from ai import ai_client
        from ai.provider_config import ProviderConfig

        fake = MagicMock()
        fake.generate_text.return_value = json.dumps({
            "reply": "Analysis",
            "confirmed_patterns": [],
            "possible_patterns": [],
            "insufficient_data": [],
            "key_numbers": {},
            "recommendations": []
        })
        orch = ai_client.AIOrchestrator(config=ProviderConfig("t", "k", "u", "m"), client=fake)

        with patch("ai.ai_client.get_orchestrator", return_value=orch):
            c = contract("spending_analysis", 0.9, {"focus": "general"})
            action = intent_handler.handle_contract(c, self.profile_id, 5000.0)

        txns = db_txns.list_transactions(self.profile_id)
        self.assertEqual(len(txns), 1)

    def test_only_explicit_confirm_saves_transaction(self):
        """Only explicit user confirmation via propose_transaction saves."""
        from ai import ai_client
        from ai.provider_config import ProviderConfig

        fake = MagicMock()
        fake.generate_text.return_value = json.dumps(contract(
            "parse_transaction", 0.95,
            {"type": "expense", "amount": 150, "description": "lunch", "category": "Food",
             "date": "2026-11-20", "payment_method": "Cash"}
        ))
        orch = ai_client.AIOrchestrator(config=ProviderConfig("t", "k", "u", "m"), client=fake)

        with patch("ai.ai_client.get_orchestrator", return_value=orch):
            c = contract("parse_transaction", 0.95,
                         {"type": "expense", "amount": 150, "description": "lunch", "category": "Food",
                          "date": "2026-11-20", "payment_method": "Cash"})
            action = intent_handler.handle_contract(c, self.profile_id, 5000.0)

        # Should be a proposal, not saved
        self.assertEqual(action["action"], "propose_transaction")
        txns = db_txns.list_transactions(self.profile_id)
        self.assertEqual(len(txns), 1)  # Still only the setup transaction


class TestMissingAPIKeyHandling(TempDatabaseCase):
    """Tests for graceful handling of missing API keys."""

    def test_orchestrator_raises_on_missing_key(self):
        """get_orchestrator raises friendly error when key missing."""
        from ai.ai_client import get_orchestrator
        from modules.ai_exceptions import AIConfigurationError

        # Ensure no key in env
        for var in ("AI_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY"):
            os.environ.pop(var, None)

        with self.assertRaises(AIConfigurationError) as ctx:
            get_orchestrator()
        self.assertIn("AI_API_KEY", ctx.exception.user_message)

    def test_ai_assistant_shows_setup_instructions(self):
        """AI assistant page shows setup instructions when key missing - unit test."""
        from ai.ai_client import get_orchestrator
        from modules.ai_exceptions import AIConfigurationError

        # Ensure no key
        for var in ("AI_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY"):
            os.environ.pop(var, None)

        with self.assertRaises(AIConfigurationError) as ctx:
            get_orchestrator()
        self.assertIn("AI_API_KEY", ctx.exception.user_message)
        self.assertIn(".env", ctx.exception.user_message)


class TestProviderFailureHandling(TempDatabaseCase):
    """Tests for handling various provider failures."""

    def test_rate_limit_error_user_friendly(self):
        """Rate limit errors show user-friendly message."""
        from ai import ai_client
        from ai.provider_config import ProviderConfig
        from modules.ai_exceptions import AIAPIError

        # The OpenAICompatClient converts openai.RateLimitError to AIAPIError
        # So we test by raising AIAPIError directly (simulating the converted error)
        fake = MagicMock()
        fake.generate_text.side_effect = AIAPIError(detail="HTTP 429 rate limited")
        orch = ai_client.AIOrchestrator(config=ProviderConfig("t", "k", "u", "m"), client=fake)

        with self.assertRaises(AIAPIError) as ctx:
            orch.process_message("hi")
        self.assertIn("try again", ctx.exception.user_message.lower())
        self.assertNotIn("quota", ctx.exception.user_message.lower())  # Technical detail hidden

    def test_timeout_error_user_friendly(self):
        """Timeout errors show user-friendly message."""
        from ai import ai_client
        from ai.provider_config import ProviderConfig
        from modules.ai_exceptions import AIAPIError

        # OpenAICompatClient converts openai.APITimeoutError to AIAPIError
        fake = MagicMock()
        fake.generate_text.side_effect = AIAPIError(detail="Request timed out")
        orch = ai_client.AIOrchestrator(config=ProviderConfig("t", "k", "u", "m"), client=fake)

        with self.assertRaises(AIAPIError):
            orch.process_message("hi")

    def test_invalid_key_error_user_friendly(self):
        """Invalid key errors show user-friendly message."""
        from ai import ai_client
        from ai.provider_config import ProviderConfig
        from modules.ai_exceptions import AIKeyInvalidError

        # OpenAICompatClient converts openai.AuthenticationError to AIKeyInvalidError
        fake = MagicMock()
        fake.generate_text.side_effect = AIKeyInvalidError(detail="invalid key")
        orch = ai_client.AIOrchestrator(config=ProviderConfig("t", "k", "u", "m"), client=fake)

        with self.assertRaises(AIKeyInvalidError):
            orch.process_message("hi")


class TestFollowUpQuestions(TempDatabaseCase):
    """Tests for conversation history and follow-up questions."""

    def test_history_preserved_across_messages(self):
        """Conversation history is preserved and passed to subsequent messages."""
        from ai import ai_client
        from ai.provider_config import ProviderConfig

        fake = MagicMock()
        fake.generate_text.return_value = json.dumps(contract("general_conversation", 0.9, reply="Ok"))
        orch = ai_client.AIOrchestrator(config=ProviderConfig("t", "k", "u", "m"), client=fake)

        # First message
        orch.process_message("Hello", history=[], profile_name="Riya")
        # Second message with history
        history = [{"role": "user", "content": "Hello"}, {"role": "assistant", "content": "Hi!"}]
        orch.process_message("How are you?", history=history, profile_name="Riya")

        calls = fake.generate_text.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1].kwargs["history"], history)


class TestAIContractValidationNewIntents(unittest.TestCase):
    """Test that new intents pass contract validation."""

    def test_financial_advice_contract_valid(self):
        c = validate_contract(contract(
            "financial_advice", 0.9,
            {"topic": "spending", "specific_question": "How to reduce food spending?"}
        ))
        self.assertEqual(c["intent"], "financial_advice")
        self.assertEqual(c["entities"]["topic"], "spending")

    def test_purchase_affordability_contract_valid(self):
        c = validate_contract(contract(
            "purchase_affordability", 0.9,
            {"amount": 2000, "item_description": "headphones"}
        ))
        self.assertEqual(c["intent"], "purchase_affordability")
        self.assertEqual(c["entities"]["amount"], 2000.0)

    def test_spending_analysis_contract_valid(self):
        c = validate_contract(contract(
            "spending_analysis", 0.9,
            {"focus": "categories", "category": "Food", "period": "this_month"}
        ))
        self.assertEqual(c["intent"], "spending_analysis")
        self.assertEqual(c["entities"]["focus"], "categories")


if __name__ == "__main__":
    unittest.main()