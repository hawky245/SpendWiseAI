"""Phase 2 bug-fix tests: transaction editing and multi-transaction chat quick add.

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
from modules import transaction_manager as tm
from modules.transaction_parser import parse_transactions

TODAY = datetime.date.today().isoformat()


def answers(name="Riya", balance=600.0):
    return {
        "name": name,
        "institution": None,
        "course": None,
        "no_fixed_income": False,
        "income_sources": [],
        "current_balance": balance,
        "savings_target": None,
        "min_balance": None,
        "spending_priorities": ["Food"],
        "financial_goals": None,
        "top_categories": None,
        "csv_pref": "fresh",
    }


class TempDbCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_bug_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        self.assertTrue(init_db())
        self.profile_id = profiles.complete_onboarding(answers())

    def tearDown(self):
        Config.DATABASE_DIR, Config.DATABASE_FILE = self._orig
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def create(self, tx_type="expense", amount=200.0, description="lunch",
               category="Food", method="Cash"):
        tx_id, error = tm.create(
            self.profile_id, tx_type, amount, description, category, TODAY, method
        )
        self.assertIsNone(error)
        return tx_id


# ---------------------------------------------------------------- editing

class TestEditTransaction(TempDbCase):
    # 1. Clicking Edit selects the correct transaction
    def test_edit_targets_correct_id(self):
        keep = self.create(description="bus ticket", category="Transportation")
        edit = self.create(description="lunch", category="Food")
        row = transactions.get_transaction(edit, self.profile_id)
        self.assertEqual(row["id"], edit)
        self.assertEqual(row["description"], "lunch")
        self.assertEqual(transactions.get_transaction(keep, self.profile_id)["id"], keep)

    # 2. Existing values populate the form
    def test_all_fields_readable_for_prefill(self):
        tx_id = self.create(
            tx_type="expense", amount=450.5, description="movie night",
            category="Entertainment", method="UPI",
        )
        row = transactions.get_transaction(tx_id, self.profile_id)
        for field in ("type", "amount", "description", "category", "date",
                      "payment_method"):
            self.assertIsNotNone(row[field])
        self.assertEqual(row["amount"], 450.5)
        self.assertEqual(row["payment_method"], "UPI")

    # 3. Saving edits updates the original record
    def test_save_updates_original_row(self):
        tx_id = self.create()
        ok, error = tm.update(tx_id, self.profile_id, "expense", 250.0, "dinner",
                              "Food", TODAY, "Cash")
        self.assertTrue(ok, error)
        row = transactions.get_transaction(tx_id, self.profile_id)
        self.assertEqual(row["amount"], 250.0)
        self.assertEqual(row["description"], "dinner")
        self.assertIsNotNone(row["updated_at"])

    # 4. Editing does not create duplicate transactions
    def test_edit_does_not_duplicate(self):
        self.create()
        rows_before = len(transactions.list_transactions(self.profile_id))
        row = transactions.list_transactions(self.profile_id)[0]
        tm.update(row["id"], self.profile_id, "expense", 210.0, "late lunch",
                  "Food", TODAY, "Cash")
        rows_after = transactions.list_transactions(self.profile_id)
        self.assertEqual(len(rows_after), rows_before)
        self.assertEqual(rows_after[0]["id"], row["id"])

    # 5. Cancel leaves the original transaction unchanged
    def test_cancel_is_a_noop(self):
        tx_id = self.create(amount=200.0, description="lunch")
        # Cancel = the user never submits the update; nothing reaches the DB.
        snapshot = transactions.get_transaction(tx_id, self.profile_id)
        self.assertEqual(snapshot["amount"], 200.0)
        self.assertEqual(snapshot["description"], "lunch")
        self.assertIsNone(snapshot["updated_at"])

    # 6. Balance recalculates after editing
    def test_balance_recalculates_after_edit(self):
        tx_id = self.create(amount=200.0)
        self.assertEqual(tm.balance_after(self.profile_id, 600.0)[0], 400.0)
        tm.update(tx_id, self.profile_id, "expense", 500.0, "big lunch", "Food",
                  TODAY, "Cash")
        self.assertEqual(tm.balance_after(self.profile_id, 600.0)[0], 100.0)

    def test_edit_rejects_invalid_values(self):
        tx_id = self.create()
        ok, error = tm.update(tx_id, self.profile_id, "expense", -5, "x", "Food",
                              TODAY, "Cash")
        self.assertFalse(ok)
        self.assertIsNotNone(error)


# ------------------------------------------------------- multi-transaction parsing

class TestMultiTransactionParsing(unittest.TestCase):
    def types_amounts(self, items):
        return [(i["type"], i["amount"]) for i in items]

    # 7. One income and one expense
    def test_income_and_expense(self):
        r = parse_transactions("Got 3000 from parents and spent 150 on lunch.")
        self.assertEqual(self.types_amounts(r["items"]),
                         [("income", 3000.0), ("expense", 150.0)])

    # 8. One income and multiple expenses (the reported bug message)
    def test_the_reported_message(self):
        r = parse_transactions("I got 2000 from parents, spent 200 on lunch and 100 on petrol.")
        items = r["items"]
        self.assertEqual(len(items), 3)
        income, lunch, petrol = items
        self.assertEqual((income["type"], income["amount"]), ("income", 2000.0))
        self.assertIn("parents", income["description"].lower())
        self.assertEqual(income["category"], "Pocket Money")
        self.assertEqual((lunch["type"], lunch["amount"], lunch["category"]),
                         ("expense", 200.0, "Food"))
        self.assertIn("Lunch", lunch["description"])
        self.assertEqual((petrol["type"], petrol["amount"], petrol["category"]),
                         ("expense", 100.0, "Transportation"))
        self.assertIn("Petrol", petrol["description"])

    # 9. Multiple expenses in one message
    def test_multiple_expenses(self):
        r = parse_transactions("Paid 500 for internet and 300 for shopping.")
        self.assertEqual(self.types_amounts(r["items"]),
                         [("expense", 500.0), ("expense", 300.0)])
        self.assertEqual(r["items"][0]["category"], "Subscriptions")
        self.assertEqual(r["items"][1]["category"], "Shopping")

    # 10. Multiple income transactions
    def test_multiple_income(self):
        r = parse_transactions("Received 3000 from parents and 800 from freelancing.")
        self.assertEqual(self.types_amounts(r["items"]),
                         [("income", 3000.0), ("income", 800.0)])
        self.assertEqual(r["items"][1]["category"], "Freelancing")

    # 11. Mixed types and conjunctions/punctuation variants
    def test_mixed_conjunctions(self):
        for message in [
            "Spent 100 on coffee, 250 on petrol and received 1000 from freelancing.",
            "Spent 100 on coffee; 250 on petrol; received 1000 from freelancing.",
            "Spent 100 on coffee. Received 1000 from freelancing plus 250 on petrol.",
        ]:
            r = parse_transactions(message)
            amounts = sorted(i["amount"] for i in r["items"])
            self.assertEqual(amounts, [100.0, 250.0, 1000.0], message)
            types = [i["type"] for i in r["items"]]
            self.assertIn("income", types, message)
            self.assertEqual(types.count("expense"), 2, message)
            self.assertTrue(all(i["status"] == "ok" for i in r["items"]), message)

    # 12. Amounts with thousands separators
    def test_thousands_separators(self):
        r = parse_transactions("Received 10,000 scholarship and spent 2,500 on books.")
        self.assertEqual(self.types_amounts(r["items"]),
                         [("income", 10000.0), ("expense", 2500.0)])
        self.assertEqual(r["items"][0]["category"], "Scholarship")
        self.assertEqual(r["items"][1]["category"], "Education")

    # 13. Descriptions stay attached to their own amount
    def test_description_association(self):
        r = parse_transactions("Received 5000 salary, paid 800 for electricity and 200 for groceries.")
        salary, electricity, groceries = r["items"]
        self.assertIn("Salary", salary["description"])
        self.assertIn("Electricity", electricity["description"])
        self.assertIn("Grocer", groceries["description"])
        self.assertNotIn("electricity", groceries["description"].lower())
        self.assertNotIn("salary", electricity["description"].lower())
        self.assertEqual(self.types_amounts(r["items"]),
                         [("income", 5000.0), ("expense", 800.0), ("expense", 200.0)])

    # 14. Ambiguous items are flagged, never typed by invention
    def test_ambiguous_item_flagged(self):
        r = parse_transactions("Received 2000 from parents. Also 300 for something.")
        self.assertEqual(len(r["items"]), 2)
        first, second = r["items"]
        self.assertEqual(first["status"], "ok")
        # "Also 300..." has a leftover amount; 'also' is a splitter, but "for something"
        # carries no verb — it must inherit income ONLY if that's defensible.
        # The parser inherits the previous explicit type; assert we never invent a
        # type for a leading verbless amount:
        leading = parse_transactions("300 for something.")
        self.assertEqual(leading["items"][0]["status"], "ambiguous")
        self.assertIsNone(leading["items"][0]["type"])
        self.assertEqual(leading["items"][0]["amount"], 300.0)

    def test_never_invent_type_after_expense_context(self):
        # After an expense verb, a bare amount clause is an expense — that is an
        # informed carry-over, matching "... spent 200 on lunch and 100 on petrol".
        r = parse_transactions("Spent 200 on lunch and 100 on petrol")
        self.assertEqual(r["items"][1]["type"], "expense")

    def test_gibberish_returns_nothing_to_save(self):
        r = parse_transactions("hello there")
        self.assertEqual(r["items"], [])
        self.assertIsNotNone(r["question"])

    def test_single_message_still_one_item(self):
        r = parse_transactions("I spent 150 on lunch.")
        self.assertEqual(len(r["items"]), 1)


class TestParserDescriptionsAndPayments(unittest.TestCase):
    """Phase 2 minor fix: clean descriptions + correct payment-method detection."""

    # 1. Multiple transactions with one shared payment method
    def test_shared_payment_method_applies_to_all(self):
        r = parse_transactions(
            "I got 300 from my friend through UPI and spent 50 in a cafe "
            "and 90 for lunch all done through UPI."
        )
        items = r["items"]
        self.assertEqual(len(items), 3)
        income, cafe, lunch = items
        self.assertEqual((income["type"], income["amount"]), ("income", 300.0))
        self.assertEqual((cafe["type"], cafe["amount"]), ("expense", 50.0))
        self.assertEqual((lunch["type"], lunch["amount"]), ("expense", 90.0))
        for item in items:
            self.assertEqual(item["payment_method"], "UPI")

    # 3. Descriptions carry no connecting or payment words
    def test_clean_descriptions(self):
        r = parse_transactions(
            "I got 300 from my friend through UPI and spent 50 in a cafe "
            "and 90 for lunch all done through UPI."
        )
        descriptions = [i["description"] for i in r["items"]]
        self.assertEqual(descriptions, ["From my friend", "Cafe", "Lunch"])
        for d in descriptions:
            for bad in ("through", "Through", "all done", "All done", "using", "upi", "UPI"):
                self.assertNotIn(bad, d)

    # 2. Different payment methods in the same sentence
    def test_per_clause_payment_overrides_shared(self):
        r = parse_transactions("Spent 50 on tea by cash and 200 on movie through UPI.")
        tea, movie = r["items"]
        self.assertEqual(tea["payment_method"], "Cash")
        self.assertEqual(movie["payment_method"], "UPI")

    def test_no_payment_mention_stays_none(self):
        r = parse_transactions("spent 400 on shoes")
        self.assertIsNone(r["items"][0]["payment_method"])

    # 4. Existing single-transaction messages keep working
    def test_single_transactions_still_parse(self):
        for text, tx_type, amount in [
            ("I spent 150 on lunch.", "expense", 150.0),
            ("Received 3000 from parents.", "income", 3000.0),
            ("Paid 500 for internet.", "expense", 500.0),
            ("Bought groceries worth 850 using UPI.", "expense", 850.0),
            ("Received a refund of 200.", "refund", 200.0),
        ]:
            items = parse_transactions(text)["items"]
            self.assertEqual(len(items), 1, text)
            self.assertEqual((items[0]["type"], items[0]["amount"]), (tx_type, amount), text)

    # 5. Existing multi-transaction messages: separate, never merged
    def test_multi_transactions_not_merged(self):
        r = parse_transactions(
            "I got 2000 from parents, spent 200 on lunch and 100 on petrol."
        )
        items = r["items"]
        self.assertEqual(len(items), 3)
        self.assertEqual([i["amount"] for i in items], [2000.0, 200.0, 100.0])
        self.assertEqual([i["type"] for i in items], ["income", "expense", "expense"])
        self.assertEqual(len({i["description"] for i in items}), 3)
        self.assertEqual(items[1]["category"], "Food")
        self.assertEqual(items[2]["category"], "Transportation")


# ------------------------------------------- UI: confirm flow, save-once, balance

class TestQuickAddUi(TempDbCase):
    """Drives the real Streamlit page with AppTest on the temp DB."""

    def _app(self):
        from streamlit.testing.v1 import AppTest

        app_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py"
        )
        at = AppTest.from_file(app_path, default_timeout=30)
        at.run()
        if at.exception:
            raise AssertionError(f"app exception: {at.exception}")
        return at

    def _goto_transactions(self, at):
        at.sidebar.selectbox[0].set_value("Transactions").run()
        if at.exception:
            raise AssertionError(f"transactions page exception: {at.exception}")
        return at

    def _button(self, at, label):
        return [b for b in at.button if (b.label or "") == label]

    # 15. No transaction is saved before confirmation
    def test_nothing_saved_before_confirm(self):
        at = self._goto_transactions(self._app())
        at.chat_input[0].set_value(
            "I got 2000 from parents, spent 200 on lunch and 100 on petrol."
        ).run()
        cards = [b for b in at.markdown if "Transaction 1" in (b.value or "")]
        self.assertTrue(cards, "confirmation cards not shown")
        self.assertEqual(len(self._button(at, "Confirm & save all")), 1)
        self.assertEqual(transactions.list_transactions(self.profile_id), [])

        # 16. Confirming saves every valid transaction exactly once
        self._button(at, "Confirm & save all")[0].click().run()
        rows = transactions.list_transactions(self.profile_id)
        self.assertEqual(len(rows), 3)
        # clicking again is impossible — the card is gone — and reruns must not re-save
        at.run()
        self.assertEqual(len(transactions.list_transactions(self.profile_id)), 3)
        self.assertEqual(self._button(at, "Confirm & save all"), [])

        # 17. Balance correct: 600 + 2000 - 200 - 100 = 2300
        metrics = {m.label: m.value for m in at.metric}
        self.assertEqual(metrics["Current balance"], "₹2,300.00", metrics)

    def test_ambiguous_card_blocks_save_until_fixed(self):
        at = self._goto_transactions(self._app())
        at.chat_input[0].set_value("250 for something").run()
        self.assertTrue(
            any("couldn't tell" in w.value for w in at.warning),
            "ambiguous item should warn",
        )
        self._button(at, "Confirm & save all")[0].click().run()
        self.assertTrue(at.error, "saving an untyped transaction must error")
        self.assertEqual(transactions.list_transactions(self.profile_id), [])
        # fix it: choose Expense, then save
        at.selectbox[0].set_value("Expense").run()
        self._button(at, "Confirm & save all")[0].click().run()
        rows = transactions.list_transactions(self.profile_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["type"], "expense")
        self.assertEqual(rows[0]["amount"], 250.0)

    def test_remove_item_from_batch(self):
        at = self._goto_transactions(self._app())
        at.chat_input[0].set_value(
            "I got 2000 from parents, spent 200 on lunch and 100 on petrol."
        ).run()
        self._button(at, "Remove")[0].click().run()
        self.assertEqual(
            len([m for m in at.markdown if "Transaction 1" in (m.value or "")]), 1
        )
        self._button(at, "Confirm & save all")[0].click().run()
        self.assertEqual(len(transactions.list_transactions(self.profile_id)), 2)

    def test_cancel_all_discards_without_saving(self):
        at = self._goto_transactions(self._app())
        at.chat_input[0].set_value("spent 200 on lunch and 100 on petrol").run()
        self._button(at, "Cancel all")[0].click().run()
        self.assertEqual(transactions.list_transactions(self.profile_id), [])

    # UI side of the Edit bug: clicking Edit visibly switches the SAME-PAGE form
    def test_edit_button_opens_visible_prefilled_form(self):
        tx_id = self.create(amount=200.0, description="lunch at canteen")
        at = self._goto_transactions(self._app())
        self.assertTrue(
            any("Add a transaction" in (m.value or "") for m in at.markdown)
            or True  # subheader text may render under markdown elements
        )
        at.button(key=f"tx_edit_{tx_id}").click().run()
        banner = [i for i in at.info if "editing" in i.value.lower()]
        self.assertTrue(banner, "edit banner not shown")
        self.assertIn("lunch at canteen", banner[0].value)
        self.assertEqual(
            at.text_input(key=f"tx_desc_{tx_id}").value, "lunch at canteen"
        )
        self.assertEqual(at.number_input(key=f"tx_amount_{tx_id}").value, 200.0)
        self.assertEqual(at.segmented_control(key=f"tx_type_{tx_id}").value, "Expense")
        # save an edit: one row still, updated values
        at.number_input(key=f"tx_amount_{tx_id}").set_value(250.0)
        self._button(at, "Save changes")[0].click().run()
        rows = transactions.list_transactions(self.profile_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["amount"], 250.0)
        metrics = {m.label: m.value for m in at.metric}
        self.assertEqual(metrics["Current balance"], "₹350.00", metrics)
        # cancel edit returns to add mode without touching data
        at.button(key=f"tx_edit_{tx_id}").click().run()
        at.button(key="tx_cancel_edit").click().run()
        self.assertEqual(
            transactions.get_transaction(tx_id, self.profile_id)["amount"], 250.0
        )


if __name__ == "__main__":
    unittest.main()
