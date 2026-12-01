"""Regression tests for the Phase 8 audit fixes.

Each test pins one defect the audit found, so the clean-up cannot silently revert.
"""

import datetime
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
from modules import balance_calculator as calc
from modules import insights as ins
from modules import transaction_manager as tm
from modules.ai_exceptions import (
    AIError, AIAPIError, AIConfigurationError, AIKeyInvalidError, AIKeyMissingError,
)


class AuditCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_audit_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        self.assertTrue(init_db())
        patcher = patch("ai.ai_client.get_orchestrator", side_effect=AIKeyMissingError())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.month = ins.current_month_key()
        self.pid = profiles.complete_onboarding({
            "name": "Riya", "institution": "DU", "course": "CS", "no_fixed_income": True,
            "income_sources": [], "current_balance": 5000.0, "savings_target": None,
            "min_balance": None, "spending_priorities": None, "financial_goals": None,
            "top_categories": None, "csv_pref": "fresh",
        })

    def tearDown(self):
        Config.DATABASE_DIR, Config.DATABASE_FILE = self._orig
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _app(self, page=None):
        from streamlit.testing.v1 import AppTest

        at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60)
        at.run()
        self.assertEqual([e.value for e in at.exception], [])
        if page:
            at.sidebar.selectbox[0].set_value(page).run()
            self.assertEqual([e.value for e in at.exception], [])
        return at


class TestProviderNeutralMessaging(AuditCase):
    def test_dashboard_ai_caption_no_longer_asks_for_a_google_key(self):
        tm.create(self.pid, "expense", 100.0, "Tea", "Food", f"{self.month}-02", "Cash")
        at = self._app("Dashboard")
        captions = " ".join(c.value for c in at.caption)
        self.assertNotIn("GOOGLE_API_KEY", captions)
        if "AI insights are unavailable" in captions:
            self.assertIn("AI_API_KEY", captions)

    def test_settings_page_title_uses_the_material_icon_format(self):
        at = self._app("Settings")
        titles = " ".join(t.value for t in at.title)
        self.assertIn("Settings", titles)
        self.assertNotIn("⚙", titles)         # emoji replaced by :material/settings:
        self.assertNotIn(":material.", titles)

    def test_onboarding_review_offers_the_shipped_csv_import(self):
        from modules import onboarding_flow as flow

        state = flow.initial_state()
        for step_id, value in [("name", "Riya"), ("institution", "DU"), ("course", "CS"),
                               ("income_intro", flow.INCOME_TYPES[0]), ("income_amount", 1000.0),
                               ("income_frequency", flow.FREQUENCIES[0]), ("income_date", None),
                               ("income_desc", None), ("income_more", "No, that's all"),
                               ("balance", 1000.0), ("savings_target", None),
                               ("min_balance", None), ("priorities", ["Food"]), ("goals", None),
                               ("top_categories", ["Food"]), ("csv_pref",
                                "Yes, I want to import my previous transactions")]:
            error = flow.apply_answer(state, value)
            self.assertIsNone(error, f"{step_id}: {error}")
        self.assertTrue(state["answers"]["csv_pref"] == "import")

        # The review label must describe the shipped feature, not a future phase.
        from ui import onboarding as onb_ui

        source = open(os.path.join(ROOT, "ui", "onboarding.py"), encoding="utf-8").read()
        self.assertNotIn("coming in Phase", source)
        self.assertIn("CSV import is on the Transactions page", source)
        self.assertTrue(callable(onb_ui.render_onboarding))


class TestAiErrorSafetyAndRetry(unittest.TestCase):
    def test_str_is_always_the_user_safe_message(self):
        error = AIAPIError(detail="HTTP 401 for Bearer sk-supersecret-key")
        self.assertNotIn("supersecret", str(error))
        self.assertIn("supersecret", error.detail)          # still available for logs
        self.assertIsInstance(str(AIKeyMissingError()), str)

    def test_transient_provider_errors_are_still_retried(self):
        from ai.ai_client import AIOrchestrator
        from ai.provider_config import ProviderConfig

        contract = {"intent": "get_balance", "confidence": 0.9, "entities": {},
                    "reply": "", "clarification_question": None}
        details = ("HTTP 429 rate limited", "Request timed out.", "Connection error.",
                   "Error code: 503 — Service Unavailable")
        for detail in details:
            fake = MagicMock()
            fake.generate_text.side_effect = [AIAPIError(detail=detail), json.dumps(contract)]
            orch = AIOrchestrator(config=ProviderConfig("t", "k", "u", "m"), client=fake)
            self.assertEqual(orch.process_message("x")["intent"], "get_balance", detail)
            self.assertEqual(fake.generate_text.call_count, 2, detail)

    def test_permanent_errors_are_not_retried(self):
        from ai.ai_client import AIOrchestrator
        from ai.provider_config import ProviderConfig

        fake = MagicMock()
        fake.generate_text.side_effect = AIAPIError(detail="HTTP 400 bad request")
        orch = AIOrchestrator(config=ProviderConfig("t", "k", "u", "m"), client=fake)
        with self.assertRaises(AIAPIError):
            orch.process_message("x")
        self.assertEqual(fake.generate_text.call_count, 1)

    def test_client_construction_failure_is_not_reported_as_a_bad_key(self):
        from ai.openai_compat_client import OpenAICompatClient
        from ai.provider_config import ProviderConfig

        config = ProviderConfig("custom", "k", "not a url", "m")
        with patch("openai.OpenAI", side_effect=ValueError("invalid url")):
            with self.assertRaises(AIConfigurationError) as ctx:
                OpenAICompatClient(config)
        self.assertNotIsInstance(ctx.exception, AIKeyInvalidError)
        self.assertIn("AI_BASE_URL", ctx.exception.user_message)


class TestCsvImportErrorsAreVisible(AuditCase):
    def test_failed_rows_are_reported_even_when_others_imported(self):
        at = self._app("Transactions")
        csv_path = os.path.join(ROOT, "sample_statements",
                                "bank_style_withdrawal_deposit.csv")
        with open(csv_path, "rb") as handle:
            payload = handle.read()
        at.file_uploader(key="csv_uploader").set_value(
            [(os.path.basename(csv_path), payload, "text/csv")]).run()
        at.checkbox(key="csv_confirm_import").set_value(True).run()

        import ui.transactions as ui_tx

        with patch.object(ui_tx, "import_transactions",
                          return_value=(2, ["Row 5: bad date", "Row 9: no amount"])):
            next(b for b in at.button
                 if b.key == "csv_do_import").set_value(True).run()

        errors = " ".join(e.value for e in at.error)
        self.assertIn("Row 5: bad date", errors)
        self.assertIn("could not be imported", errors)


class TestMonthBoundaryRobustness(unittest.TestCase):
    """The month rolled over while these tests were written; the maths must not care.

    Three Phase 7 fixtures hardcoded "2026-11" as if it were always the current month.
    The app was right on 2026-12-01; the fixtures were fixed to anchor at runtime.
    These tests pin the underlying month maths at calendar boundaries.
    """

    def test_month_range_at_boundary_dates(self):
        cases = [
            (datetime.date(2026, 12, 1), "2026-12-01", "2026-12-31"),
            (datetime.date(2026, 12, 31), "2026-12-01", "2026-12-31"),
            (datetime.date(2027, 1, 1), "2027-01-01", "2027-01-31"),
            (datetime.date(2028, 2, 1), "2028-02-01", "2028-02-29"),   # leap year
            (datetime.date(2026, 2, 28), "2026-02-01", "2026-02-28"),
        ]
        for today, start, end in cases:
            with self.subTest(today=today.isoformat()):
                self.assertEqual(calc.current_month_range(today), (start, end))

    def test_insight_month_key_matches_the_balance_engine_range(self):
        start, _end = calc.current_month_range()
        self.assertEqual(ins.current_month_key(), start[:7])

    def test_month_key_range_helper_matches(self):
        self.assertEqual(ins._month_range_from_key("2028-02"), ("2028-02-01", "2028-02-29"))
        self.assertEqual(ins._month_range_from_key("2026-12"), ("2026-12-01", "2026-12-31"))
        self.assertEqual(ins._prev_month_key("2026-01"), "2025-12")


class TestDashboardUsesSharedMonthSource(AuditCase):
    def test_budget_summary_month_equals_current_month_key(self):
        from modules import budget_manager as bm

        _id, error = bm.create_budget(self.pid, "Food budget", "Food", 1000.0, self.month)
        self.assertIsNone(error)
        at = self._app("Dashboard")
        text = " ".join([s.value for s in at.subheader] + [m.value for m in at.metric])
        self.assertIn(self.month, text)
        self.assertIn("Budget Summary", text)
        self.assertNotIn("use the sidebar to explore", text)   # dangling sentence removed


if __name__ == "__main__":
    unittest.main()
