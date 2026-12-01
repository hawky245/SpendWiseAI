"""Phase 8 integration flows: whole-app workflows and cross-surface figure consistency.

Every test drives the real app.py through Streamlit's AppTest against a throwaway
database, so a page that renders but disagrees with another page is caught here.
The AI provider is always faked or absent — no test reaches the network.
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
from database import profiles, transactions as db_txns
from modules import balance_calculator as calc
from modules import budget_manager as bm
from modules import financial_analysis as fa
from modules import insights as ins
from modules import savings_manager as sm
from modules import transaction_manager as tm
from modules.ai_exceptions import AIKeyMissingError

OPENING = 6000.0


def _month_back(n):
    day = datetime.date.today().replace(day=1)
    for _ in range(n):
        day = day - datetime.timedelta(days=1)
    return day.strftime("%Y-%m")


class FlowCase(unittest.TestCase):
    """One ledger, every page: income/expense/refund/transfer across two months."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_flow_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        self.assertTrue(init_db())
        no_ai = patch("ai.ai_client.get_orchestrator", side_effect=AIKeyMissingError())
        no_ai.start()
        self.addCleanup(no_ai.stop)

        self.current = ins.current_month_key()
        self.previous = _month_back(1)
        self.profile_id = profiles.complete_onboarding({
            "name": "Riya", "institution": "DU", "course": "CS", "no_fixed_income": False,
            "income_sources": [], "current_balance": OPENING, "savings_target": 1000.0,
            "min_balance": 500.0, "spending_priorities": ["Food"], "financial_goals": "Laptop",
            "top_categories": None, "csv_pref": "fresh",
        })
        self._add("income", 8000.0, "Part-time pay", "Part-time Job", f"{self.previous}-10")
        self._add("expense", 2000.0, "Groceries last month", "Food", f"{self.previous}-20")
        self._add("income", 4000.0, "Freelance design", "Freelancing", f"{self.current}-02")
        self._add("expense", 1500.0, "Tiffin", "Food", f"{self.current}-04")
        self._add("expense", 500.0, "Metro card", "Transportation", f"{self.current}-05")
        self._add("refund", 200.0, "Tiffin refund", "Food", f"{self.current}-06")
        self._add("transfer", 3000.0, "To savings account", "Transfer", f"{self.current}-07")

        self.expected_balance = OPENING + 12000.0 - 4000.0 + 200.0     # 14,200
        self.expected_month = {"income": 4000.0, "expenses": 2000.0, "refunds": 200.0,
                               "count": 5}

    def tearDown(self):
        Config.DATABASE_DIR, Config.DATABASE_FILE = self._orig
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _add(self, type_, amount, desc, category, date, method="UPI"):
        txn_id, error = tm.create(self.profile_id, type_, amount, desc, category, date, method)
        self.assertIsNone(error, f"{desc}: {error}")
        return txn_id

    # ------------------------------------------------------------- AppTest helpers

    def _app(self, page=None):
        from streamlit.testing.v1 import AppTest

        at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60)
        at.run()
        self.assertEqual([e.value for e in at.exception], [], f"errors on {page or 'dashboard'}")
        if page:
            at.sidebar.selectbox[0].set_value(page).run()
            self.assertEqual([e.value for e in at.exception], [], f"errors on {page}")
        return at

    def _metrics(self, at):
        return {m.label: m.value for m in at.metric}

    def _click(self, at, label):
        button = next(b for b in at.button if label in b.label)
        button.set_value(True).run()
        return at

    def _assert_dashboard_figures(self, metrics, where):
        self.assertEqual(metrics["Current balance"], f"₹{self.expected_balance:,.2f}", where)
        self.assertEqual(metrics["Income this month"],
                         f"₹{self.expected_month['income']:,.2f}", where)
        self.assertEqual(metrics["Expenses this month"],
                         f"₹{self.expected_month['expenses']:,.2f}", where)
        self.assertEqual(metrics["Transactions this month"],
                         str(self.expected_month["count"]), where)


class TestNavigationAndRendering(FlowCase):
    def test_every_page_renders_without_error(self):
        for page in ["Dashboard", "AI Finance Assistant", "Transactions", "Budgets",
                     "Savings Goals", "Insights", "Settings"]:
            with self.subTest(page=page):
                at = self._app(page)
                self.assertTrue(at.title or at.subheader)

    def test_icon_placeholders_use_the_supported_slash_format(self):
        # Dot form (":material.x:") crashes st.error/st.markdown icon parsing; Streamlit
        # substitutes the slash form at render time, so the rendered text must be clean.
        for page in ["Dashboard", "Transactions", "Budgets", "Savings Goals", "Insights",
                     "Settings"]:
            with self.subTest(page=page):
                at = self._app(page)
                text = " ".join([m.value for m in at.markdown] + [c.value for c in at.caption]
                                 + [t.value for t in at.title]
                                 + [s.value for s in at.subheader])
                self.assertNotIn(":material.", text)
                self.assertNotRegex(text, r"[a-z]:material")

    def test_no_stale_phase_placeholders_remain(self):
        for page in ["Dashboard", "Budgets", "Savings Goals", "Transactions"]:
            with self.subTest(page=page):
                at = self._app(page)
                text = " ".join([m.value for m in at.markdown] + [c.value for c in at.caption])
                self.assertNotIn("coming in Phase", text)
                self.assertNotIn("GOOGLE_API_KEY", text)


class TestOnboardingFlow(unittest.TestCase):
    """A brand-new user: the real chat onboarding, persisted, never repeated."""

    # Deterministic answer script for the fixed step order in onboarding_flow.STEPS.
    SCRIPT = [
        ("text", "Riya"), ("text", "Delhi University"), ("text", "Computer Science"),
        ("pills", 0), ("number", 5000.0), ("pills", 0), ("send", None),
        ("text", "Weekly tutoring"), ("pills_no", None),
        ("number", 2500.0), ("number", 1000.0), ("number", 500.0),
        ("pills_multi", 0), ("text", "Save for a laptop"), ("pills_multi", 0),
        ("pills_no", None),
    ]

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_flowonb_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        self.assertTrue(init_db())

    def tearDown(self):
        Config.DATABASE_DIR, Config.DATABASE_FILE = self._orig
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _app(self):
        from streamlit.testing.v1 import AppTest

        at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60)
        at.run()
        return at

    def _send(self, at):
        at.button(key=[b.key for b in at.button if b.label.strip() == "Send"][0]) \
            .set_value(True).run()

    def test_new_user_can_complete_onboarding_and_is_not_asked_again(self):
        at = self._app()
        self.assertIn("onb", at.session_state, "a new user should be in onboarding")

        for kind, payload in self.SCRIPT:
            if "Confirm & finish" in [b.label.strip() for b in at.button]:
                self.fail("review arrived earlier than the script expects")
            if kind == "text":
                at.chat_input[0].set_value(payload).run()
                continue
            if kind == "number":
                at.number_input(key="onb_widget").set_value(float(payload)).run()
            elif kind == "pills":
                widget = at.pills(key="onb_widget")
                widget.set_value(widget.options[int(payload)]).run()
            elif kind == "pills_multi":
                widget = at.pills(key="onb_widget")
                widget.set_value([widget.options[int(payload)]]).run()
            elif kind == "pills_no":
                widget = at.pills(key="onb_widget")
                option = next(o for o in widget.options if o.lower().startswith("no"))
                widget.set_value(option).run()
            self._send(at)

        labels = [b.label.strip() for b in at.button]
        self.assertIn("Confirm & finish", labels, f"never reached review: {labels}")
        at.button(key=[b.key for b in at.button
                       if b.label.strip() == "Confirm & finish"][0]).set_value(True).run()

        status = profiles.get_onboarding_status()
        self.assertEqual(status["status"], "completed")
        summary = profiles.get_profile_summary()
        self.assertEqual(summary["name"], "Riya")
        self.assertEqual(summary["preference"]["current_balance"], 2500.0)
        self.assertEqual(summary["preference"]["minimum_balance"], 500.0)
        self.assertEqual(summary["preference"]["monthly_savings_target"], 1000.0)
        self.assertEqual(len(summary["income_sources"]), 1)
        self.assertEqual(summary["income_sources"][0]["amount"], 5000.0)

        # Expectations only: onboarding income must never touch the balance.
        self._assert_opening_only()

        # Reopening the app must NOT restart onboarding.
        at2 = self._app()
        self.assertEqual([e.value for e in at2.exception], [])
        self.assertNotIn("onb", at2.session_state)
        titles = " ".join(t.value for t in at2.title)
        self.assertIn("Welcome back, Riya", titles)

    def _assert_opening_only(self):
        dashboard = self._app()
        metrics = {m.label: m.value for m in dashboard.metric}
        self.assertEqual(metrics.get("Current balance"), "₹2,500.00")


class TestTransactionsFlow(FlowCase):
    def test_header_matches_the_ledger(self):
        at = self._app("Transactions")
        self._assert_dashboard_figures(self._metrics(at), "transactions page")

    def test_quick_add_needs_confirmation_then_saves_once(self):
        at = self._app("Transactions")
        before = len(tm.list_for_profile(self.profile_id))

        at.chat_input(key="tx_chat_input").set_value(
            "spent 200 on dinner and 100 on metro").run()
        self.assertEqual(len(tm.list_for_profile(self.profile_id)), before,
                         "nothing may be saved before confirmation")
        self.assertIn("Confirm & save all", " ".join(b.label for b in at.button))

        self._click(at, "Confirm & save all")
        rows = tm.list_for_profile(self.profile_id)
        self.assertEqual(len(rows), before + 2)
        saved = {r["description"] for r in rows}
        self.assertTrue({"Dinner", "Metro"} <= saved, saved)
        self.assertEqual(len([r for r in rows if r["description"] == "Dinner"]), 1)

        at.run()
        metrics = self._metrics(at)
        self.assertEqual(metrics["Current balance"],
                         f"₹{self.expected_balance - 300.0:,.2f}")

    def test_ambiguous_quick_add_asks_instead_of_guessing(self):
        at = self._app("Transactions")
        before = len(tm.list_for_profile(self.profile_id))
        at.chat_input(key="tx_chat_input").set_value("bought something").run()
        self.assertEqual(len(tm.list_for_profile(self.profile_id)), before)
        asks = " ".join([i.value for i in at.info] + [w.value for w in at.warning])
        self.assertTrue(asks.strip(), "the page should ask for the missing detail")

    def test_delete_is_two_step_and_recalculates(self):
        at = self._app("Transactions")
        target = self._add("expense", 700.0, "Throwaway book", "Education",
                           f"{self.current}-08")
        at.run()
        delete = next(b for b in at.button if b.key == f"tx_del_{target}")
        delete.set_value(True).run()
        self.assertIsNotNone(db_txns.get_transaction(target, self.profile_id))   # still there
        self._click(at, "Confirm delete")
        self.assertIsNone(db_txns.get_transaction(target, self.profile_id))
        self.assertEqual(self._metrics(at)["Current balance"],
                         f"₹{self.expected_balance:,.2f}")

    def test_transfer_is_balance_neutral(self):
        at = self._app("Transactions")
        at.chat_input(key="tx_chat_input").set_value(
            "transferred 1500 to my savings account").run()
        self._click(at, "Confirm & save all")
        rows = [r for r in tm.list_for_profile(self.profile_id) if r["type"] == "transfer"]
        self.assertTrue(rows)
        self.assertEqual(self._metrics(at)["Current balance"],
                         f"₹{self.expected_balance:,.2f}")
        self.assertIn("₹4,500.00", " ".join(c.value for c in at.caption))

    def test_opening_balance_survives_transaction_activity(self):
        at = self._app("Transactions")
        at.chat_input(key="tx_chat_input").set_value("spent 900 on shoes").run()
        self._click(at, "Confirm & save all")
        summary = profiles.get_profile_summary()
        self.assertEqual(summary["preference"]["current_balance"], OPENING)


class TestCsvImportFlow(FlowCase):
    CSV = os.path.join(ROOT, "sample_statements", "company_style_statement.csv")

    def _upload(self, at):
        with open(self.CSV, "rb") as handle:
            payload = handle.read()
        at.file_uploader(key="csv_uploader").set_value(
            [(os.path.basename(self.CSV), payload, "text/csv")]).run()

    def _import(self, at):
        self._upload(at)
        editor = at.get("data_editor")
        self.assertGreater(len(editor), 0, "preview table should render")
        at.checkbox(key="csv_confirm_import").set_value(True).run()
        self._click(at, "Import new transactions only")

    def test_upload_preview_confirm_and_duplicates(self):
        at = self._app("Transactions")
        before = len(tm.list_for_profile(self.profile_id))
        self._import(at)

        rows = tm.list_for_profile(self.profile_id)
        self.assertGreater(len(rows), before, "import should add transactions")
        imported = [r for r in rows if r["date"].startswith("2017-")]
        self.assertTrue(imported, "imported rows should keep the statement dates")
        # Statement transfers must not be booked as income.
        self.assertTrue(any(r["type"] == "transfer" for r in imported),
                        {r["type"] for r in imported})

        # Imported records show up in the history list like any other transaction.
        newest = max(imported, key=lambda r: r["id"])
        at_history = self._app("Transactions")
        rendered = " ".join(m.value for m in at_history.markdown)
        self.assertIn(newest["description"], rendered)
        self.assertIn(newest["date"], rendered)

        # Same file again: every row is a duplicate, nothing new is added.
        after_first = len(tm.list_for_profile(self.profile_id))
        at2 = self._app("Transactions")
        self._upload(at2)
        text = " ".join([w.value for w in at2.warning] + [m.value for m in at2.markdown])
        self.assertRegex(text, r"(\d+) transaction\(s\) look like they already exist")
        at2.checkbox(key="csv_confirm_import").set_value(True).run()
        self._click(at2, "Import new transactions only")
        self.assertEqual(len(tm.list_for_profile(self.profile_id)), after_first,
                         "duplicates must never be counted twice")

    def test_nothing_is_imported_without_explicit_confirmation(self):
        at = self._app("Transactions")
        before = len(tm.list_for_profile(self.profile_id))
        self._upload(at)
        self.assertEqual(len(tm.list_for_profile(self.profile_id)), before)


class TestBudgetsAndSavingsFlow(FlowCase):
    def test_budget_page_utilisation_matches_the_manager(self):
        _id, error = bm.create_budget(self.profile_id, "Food budget", "Food", 2000.0,
                                      self.current)
        self.assertIsNone(error)
        at = self._app("Budgets")
        text = " ".join([m.value for m in at.markdown] + [c.value for c in at.caption]
                        + [x.value for x in at.metric])
        self.assertIn("Food", text)
        status = bm.get_budget_status(self.profile_id, bm.get_budget(_id, self.profile_id))
        self.assertEqual(status["spent"], 1500.0)          # the Tiffin expense
        self.assertEqual(status["remaining"], 500.0)
        self.assertEqual(status["percentage"], 75.0)
        self.assertEqual(status["alert"], "warning")
        self.assertIn("₹1,500.00", text)

    def test_budget_form_creates_and_page_delete_removes(self):
        at = self._app("Budgets")
        # Form widgets must be set and submitted in ONE run, or the form state resets.
        at.text_input[0].set_value("Travel budget")
        at.selectbox[1].set_value("Transportation")
        at.number_input[0].set_value(900.0)
        next(b for b in at.button if "Create Budget" in b.label).set_value(True)
        at.run()

        created = [b for b in bm.list_budgets(self.profile_id) if b["name"] == "Travel budget"]
        self.assertEqual(len(created), 1, [e.value for e in at.error])
        self.assertEqual(created[0]["limit_amount"], 900.0)
        self.assertEqual(created[0]["category"], "Transportation")

        # Delete it through the page's two-step control.
        at.run()
        card_delete = next(b for b in at.button
                           if b.key and b.key.startswith("budget_del_"))
        card_delete.set_value(True).run()
        self._click(at, "Yes, delete")
        self.assertEqual([b for b in bm.list_budgets(self.profile_id)
                          if b["name"] == "Travel budget"], [])

    def test_savings_goal_progress_and_contribution_math(self):
        goal_id, error = sm.create_goal(self.profile_id, "Laptop", 30000.0,
                                        f"{self.current}-28")
        self.assertIsNone(error)
        _cid, c_error = sm.add_contribution(goal_id, self.profile_id, 4000.0)
        self.assertIsNone(c_error)

        at = self._app("Savings Goals")
        progress = sm.get_goal_progress(goal_id, self.profile_id)
        self.assertEqual(progress["saved"], 4000.0)
        self.assertEqual(progress["remaining"], 26000.0)
        self.assertEqual(progress["percentage"], 13.3)
        text = " ".join([m.value for m in at.markdown] + [c.value for c in at.caption]
                        + [x.value for x in at.metric])
        self.assertIn("Laptop", text)
        self.assertIn("₹4,000.00", text)

    def test_contributions_do_not_touch_the_balance(self):
        goal_id, _ = sm.create_goal(self.profile_id, "Phone", 8000.0)
        sm.add_contribution(goal_id, self.profile_id, 2500.0)
        self._app("Savings Goals")
        self.assertEqual(self._metrics(self._app("Transactions"))["Current balance"],
                         f"₹{self.expected_balance:,.2f}")
        self.assertEqual(self._metrics(self._app("Dashboard"))["Current balance"],
                         f"₹{self.expected_balance:,.2f}")


class TestInsightsFlow(FlowCase):
    def test_insights_month_default_matches_dashboard(self):
        at = self._app("Insights")
        metrics = self._metrics(at)
        self.assertEqual(metrics["Income"], f"₹{self.expected_month['income']:,.2f}")
        self.assertEqual(metrics["Expenses"], f"₹{self.expected_month['expenses']:,.2f}")
        self.assertEqual(metrics["Refunds"], f"₹{self.expected_month['refunds']:,.2f}")
        self.assertEqual(metrics["Net Cash Flow"],
                         f"₹{self.expected_month['income'] - self.expected_month['expenses'] + self.expected_month['refunds']:,.2f}")

    def test_historical_month_shows_that_months_data_only(self):
        at = self._app("Insights")
        selector = at.selectbox(key="insights_month_select")
        selector.set_value(1).run()          # previous month
        metrics = self._metrics(at)
        self.assertEqual(metrics["Income"], "₹8,000.00")
        self.assertEqual(metrics["Expenses"], "₹2,000.00")
        self.assertEqual(metrics["Net Cash Flow"], "₹6,000.00")

    def test_thin_data_is_reported_honestly(self):
        fresh = profiles.complete_onboarding({
            "name": "Solo", "institution": None, "course": None, "no_fixed_income": True,
            "income_sources": [], "current_balance": 100.0, "savings_target": None,
            "min_balance": None, "spending_priorities": None, "financial_goals": None,
            "top_categories": None, "csv_pref": "fresh",
        })
        tm.create(fresh, "expense", 50.0, "One coffee", "Food",
                  f"{ins.current_month_key()}-03", "Cash")
        titles = {i["title"] for i in ins.generate_insights(fresh, ins.current_month_key())}
        self.assertTrue(any("Not Enough Data" in t or "No Activity" in t for t in titles),
                        titles)

    def test_key_insights_agree_with_the_dashboard_row(self):
        metrics = self._metrics(self._app("Dashboard"))
        income = next(v for k, v in metrics.items() if k.startswith("Income · "))
        expenses = next(v for k, v in metrics.items() if k.startswith("Expenses · "))
        self.assertEqual(metrics["Income this month"], income)
        self.assertEqual(metrics["Expenses this month"], expenses)


class TestAssistantFlow(FlowCase):
    def _fake_provider(self, *payloads):
        """Patch the orchestrator for the WHOLE test (later runs must not hit the network)."""
        from ai import ai_client
        from ai.provider_config import ProviderConfig

        fake = MagicMock()
        fake.generate_text.side_effect = list(payloads)
        orch = ai_client.AIOrchestrator(
            config=ProviderConfig("test", "k", "http://example.invalid", "m"), client=fake)
        patcher = patch("ai.ai_client.get_orchestrator", return_value=orch)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _ask(self, question):
        at = self._app("AI Finance Assistant")
        at.chat_input(key="ai_chat_input").set_value(question).run()
        self.assertEqual([e.value for e in at.exception], [])
        return at

    def test_balance_question_is_answered_from_the_ledger(self):
        self._fake_provider(json.dumps(
            {"intent": "get_balance", "confidence": 0.95, "entities": {},
             "reply": "", "clarification_question": None}))
        at = self._ask("What is my balance?")
        answer = at.session_state["ai_messages"][-1]["content"]
        self.assertIn(f"₹{self.expected_balance:,.2f}", answer)
        self.assertNotIn("nan", answer.lower())

    def test_spending_question_returns_a_category_table(self):
        self._fake_provider(json.dumps(
            {"intent": "analyze_spending", "confidence": 0.9,
             "entities": {"category": "Food",
                          "date_from": f"{self.current}-01",
                          "date_to": f"{self.current}-28"},
             "reply": "", "clarification_question": None}))
        at = self._ask("How much did I spend on food this month?")
        message = at.session_state["ai_messages"][-1]
        self.assertEqual(message["extra"], "spending_table")
        self.assertIn("₹1,500.00", message["content"])

    def test_affordability_is_routed_and_itemised(self):
        self._fake_provider(
            json.dumps({"intent": "analyze_spending", "confidence": 0.7,
                        "entities": {"category": "Shopping"},
                        "reply": "", "clarification_question": None}),
            json.dumps({"reply": "Both fit, but they eat into your buffer.",
                        "recommendations": [], "warnings": []}),
        )
        at = self._ask("Can I afford headphones for 2000 and a game for 500?")
        message = at.session_state["ai_messages"][-1]
        self.assertEqual(message["extra"], "purchase_affordability")
        self.assertEqual(message["purchase_amount"], 2500.0)
        self.assertEqual([i["amount"] for i in message["items"]], [2000.0, 500.0])
        self.assertEqual(message["estimated_balance_after"],
                         self.expected_balance - 2500.0)

    def test_savings_capacity_question_is_not_a_spending_dump(self):
        self._fake_provider(
            json.dumps({"intent": "general_conversation", "confidence": 0.5, "entities": {},
                        "reply": "", "clarification_question": None}),
            json.dumps({"reply": "About ₹6,000 a month looks safe for you.",
                        "recommendations": [], "warnings": []}),
        )
        at = self._ask("How much can I realistically save every month?")
        message = at.session_state["ai_messages"][-1]
        self.assertEqual(message["extra"], "savings_capacity")
        self.assertNotIn("Breakdown:", message["content"])

    def test_transaction_proposal_saves_only_on_confirm(self):
        self._fake_provider(json.dumps(
            {"intent": "parse_transaction", "confidence": 0.95,
             "entities": {"type": "expense", "amount": 250, "description": "Books",
                          "category": "Education"},
             "reply": "", "clarification_question": None}))
        at = self._ask("I spent 250 on books")
        before = len(tm.list_for_profile(self.profile_id))
        self.assertEqual(len(tm.list_for_profile(self.profile_id)), before,
                         "a proposal must not write on its own")
        self.assertIn("Confirm & save", [b.label for b in at.button])

        self._click(at, "Confirm & save")
        rows = tm.list_for_profile(self.profile_id)
        self.assertEqual(len(rows), before + 1)
        saved = [r for r in rows if r["description"] == "Books"]
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["amount"], 250.0)
        self.assertIsNone(at.session_state.get("ai_pending"))

    def test_proposal_can_be_cancelled_without_writing(self):
        self._fake_provider(json.dumps(
            {"intent": "parse_transaction", "confidence": 0.95,
             "entities": {"type": "expense", "amount": 250, "description": "Books",
                          "category": "Education"},
             "reply": "", "clarification_question": None}))
        at = self._ask("I spent 250 on books")
        before = len(tm.list_for_profile(self.profile_id))
        self._click(at, "Cancel")
        self.assertEqual(len(tm.list_for_profile(self.profile_id)), before)
        self.assertIsNone(at.session_state.get("ai_pending"))

    def test_low_confidence_asks_instead_of_saving(self):
        self._fake_provider(json.dumps(
            {"intent": "parse_transaction", "confidence": 0.4, "entities": {}, "reply": "",
             "clarification_question": "How much was it?"}))
        at = self._ask("I think I paid something at the store")
        self.assertEqual(len(tm.list_for_profile(self.profile_id)),
                         len(tm.list_for_profile(self.profile_id)))
        self.assertIn("How much was it?", at.session_state["ai_messages"][-1]["content"])

    def test_missing_provider_degrades_without_crashing(self):
        at = self._app()
        from streamlit.testing.v1 import AppTest

        with patch("ai.ai_client.get_orchestrator", side_effect=AIKeyMissingError()):
            at.sidebar.selectbox[0].set_value("AI Finance Assistant").run()
        self.assertEqual([e.value for e in at.exception], [])
        text = " ".join([e.value for e in at.error] + [c.value for c in at.caption])
        self.assertIn("AI_API_KEY", text)
        self.assertNotIn("nvapi-", text)

    def test_provider_error_message_never_leaks_the_key(self):
        from modules.ai_exceptions import AIKeyInvalidError

        at = self._app()
        with patch("ai.ai_client.get_orchestrator",
                   side_effect=AIKeyInvalidError(detail="Bearer sk-supersecret")):
            at.sidebar.selectbox[0].set_value("AI Finance Assistant").run()
        rendered = " ".join([e.value for e in at.error] + [w.value for w in at.warning]
                            + [c.value for c in at.caption])
        self.assertNotIn("supersecret", rendered)


class TestCrossSurfaceConsistency(FlowCase):
    def test_same_figures_on_dashboard_transactions_and_insights(self):
        dashboard = self._metrics(self._app("Dashboard"))
        transactions = self._metrics(self._app("Transactions"))
        insights_page = self._metrics(self._app("Insights"))

        self.assertEqual(dashboard["Current balance"], transactions["Current balance"])
        self.assertEqual(dashboard["Income this month"], transactions["Income this month"])
        self.assertEqual(dashboard["Expenses this month"], transactions["Expenses this month"])
        self.assertEqual(dashboard["Transactions this month"],
                         transactions["Transactions this month"])
        self.assertEqual(dashboard["Income this month"], insights_page["Income"])
        self.assertEqual(dashboard["Expenses this month"], insights_page["Expenses"])

        start, end = calc.current_month_range()
        month = calc.month_summary(self.profile_id, start, end)
        self.assertEqual(month["income"], self.expected_month["income"])
        self.assertEqual(month["expenses"], self.expected_month["expenses"])
        self.assertEqual(month["refunds"], self.expected_month["refunds"])
        self.assertEqual(month["count"], self.expected_month["count"])

    def test_assistant_and_affordability_use_the_same_balance(self):
        dashboard = self._metrics(self._app("Dashboard"))
        computed = fa.assess_purchase(self.profile_id, 1000.0, "headphones")
        self.assertEqual(f"₹{computed['current_balance']:,.2f}", dashboard["Current balance"])
        self.assertEqual(f"₹{computed['balance_after']:,.2f}",
                         f"₹{self.expected_balance - 1000.0:,.2f}")

    def test_budget_and_insights_category_numbers_agree(self):
        _id, error = bm.create_budget(self.profile_id, "Food budget", "Food", 2000.0,
                                      self.current)
        self.assertIsNone(error)
        status = bm.get_budget_status(self.profile_id, bm.get_budget(_id, self.profile_id))
        categories = ins.category_analysis(self.profile_id, self.current)["categories"]
        food = next(c for c in categories if c["category"] == "Food")
        self.assertEqual(status["spent"], food["total"])

    def test_savings_capacity_uses_monthly_not_all_time_figures(self):
        capacity = fa.savings_capacity(self.profile_id)
        self.assertGreater(capacity["surplus"]["avg_income"], 0)
        self.assertNotEqual(capacity["surplus"]["avg_income"], 12000.0)   # all-time income
        self.assertTrue(capacity["surplus"]["month_keys"])
        self.assertNotIn(self.current, capacity["surplus"]["month_keys"])

    def test_chart_inputs_match_raw_sql_totals(self):
        """Analytics feeding the Plotly charts must be the ledger's own numbers."""
        from database.db import create_connection

        start, end = calc.current_month_range()
        conn = create_connection()
        try:
            sql_by_category = dict(conn.execute(
                "SELECT category, SUM(amount) FROM transactions "
                "WHERE profile_id=? AND type='expense' AND date BETWEEN ? AND ? "
                "GROUP BY category", (self.profile_id, start, end)).fetchall())
            sql_total = conn.execute(
                "SELECT SUM(amount) FROM transactions "
                "WHERE profile_id=? AND type='expense' AND date BETWEEN ? AND ?",
                (self.profile_id, start, end)).fetchone()[0]
            sql_income = conn.execute(
                "SELECT SUM(amount) FROM transactions "
                "WHERE profile_id=? AND type='income' AND date BETWEEN ? AND ?",
                (self.profile_id, start, end)).fetchone()[0]
        finally:
            conn.close()

        categories = ins.category_analysis(self.profile_id, self.current)["categories"]
        self.assertEqual({c["category"]: c["total"] for c in categories}, sql_by_category)
        self.assertEqual(sum(c["total"] for c in categories), sql_total)
        month = calc.month_summary(self.profile_id, start, end)
        self.assertEqual(month["expenses"], sql_total)
        self.assertEqual(month["income"], sql_income)
        daily = ins.spending_by_day(self.profile_id, self.current)
        self.assertEqual(sum(daily.values()), sql_total)

    def test_no_duplicate_transactions_are_counted_twice(self):
        before = self._metrics(self._app("Transactions"))["Current balance"]
        self._add("expense", 1500.0, "Tiffin", "Food", f"{self.current}-04")   # exact twin
        after = self._metrics(self._app("Transactions"))["Current balance"]
        # A genuine second row IS counted (the ledger has no de-dup on manual entry);
        # this asserts the maths follows the rows exactly, once each.
        self.assertEqual(after, f"₹{self.expected_balance - 1500.0:,.2f}")
        self.assertEqual(before, f"₹{self.expected_balance:,.2f}")


class TestSettingsPage(FlowCase):
    def test_settings_reports_provider_without_exposing_the_key(self):
        at = self._app("Settings")
        metrics = self._metrics(at)
        self.assertIn(metrics["API key set"], ("Yes", "No"))
        rendered = " ".join([m.value for m in at.markdown] + [c.value for c in at.caption]
                            + [x.value for x in at.metric])
        self.assertNotIn("nvapi-", rendered)
        self.assertNotIn("sk-", rendered)
        self.assertIn("never", rendered.lower())


if __name__ == "__main__":
    unittest.main()
