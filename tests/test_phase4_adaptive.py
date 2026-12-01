"""Adaptive bank-statement import tests (Phase 4 fix). Offline only.

Covers the 11 required scenarios: debit/credit columns, withdrawal/deposit
columns, signed amounts, Dr/Cr indicators, date formats, missing category
and payment method, running-balance columns, unrecognized columns,
ambiguous dates, duplicates, malformed files — plus AI-fallback safety.
"""

import os
import shutil
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from config import Config
from database.db import init_db
from database import profiles, transactions as db_txns
from modules import csv_import
from modules import transaction_manager as tm


def data(text):
    return text.strip().encode("utf-8")


class AnalyzeCase(unittest.TestCase):
    def analyze(self, text, **kw):
        return csv_import.analyze_csv(data(text), **kw)


class TestBankFormats(AnalyzeCase):
    # 1. Separate debit and credit columns
    def test_debit_credit_columns(self):
        r = self.analyze(
            "Date,Description,Debit,Credit\n"
            "2026-01-15,Salary,,5000\n"
            "2026-01-16,Lunch,150,\n"
        )
        self.assertEqual(r["mode"], "two_column")
        income, expense = r["transactions"]
        self.assertEqual((income["type"], income["amount"]), ("income", 5000.0))
        self.assertEqual((expense["type"], expense["amount"]), ("expense", 150.0))

    # 2. Withdrawal and deposit columns (with a running balance column present)
    def test_withdrawal_deposit_columns(self):
        r = self.analyze(
            "Txn Date,Narration,Withdrawal Amt,Deposit Amt,Closing Balance\n"
            "15/01/2026,SWIGGY ORDER,150,,4850\n"
            "16/01/2026,SALARY CREDIT,,50000,98500\n"
        )
        self.assertEqual(r["mode"], "two_column")
        expense, income = r["transactions"]
        self.assertEqual((expense["type"], expense["amount"]), ("expense", 150.0))
        self.assertEqual((income["type"], income["amount"]), ("income", 50000.0))

    # 3. Negative and positive amounts in one signed column
    def test_signed_amounts(self):
        r = self.analyze(
            "Date,Description,Amount\n"
            "2026-01-15,CAFE,-250\n"
            "2026-01-16,PAYROLL,+50000\n"
        )
        self.assertEqual(r["mode"], "amount_signed")
        expense, income = r["transactions"]
        self.assertEqual((expense["type"], expense["amount"]), ("expense", 250.0))
        self.assertEqual((income["type"], income["amount"]), ("income", 50000.0))

    # 4. Dr/Cr indicators (also with commas and quotes)
    def test_dr_cr_indicators(self):
        r = self.analyze(
            "Date,Amount,Remarks\n"
            "05/02/2026,150 Dr,CAFE\n"
            "06/02/2026,\"50,000 Cr\",SALARY\n"
        )
        self.assertEqual(r["mode"], "amount_drcr")
        expense, income = r["transactions"]
        self.assertEqual((expense["type"], expense["amount"]), ("expense", 150.0))
        self.assertEqual((income["type"], income["amount"]), ("income", 50000.0))

    # 5. Different date formats
    def test_date_formats(self):
        cases = {
            "2026-01-15": "2026-01-15",
            "15/01/2026": "2026-01-15",
            "15-01-2026": "2026-01-15",
            "15 Jan 2026": "2026-01-15",
            "15-Jan-2026": "2026-01-15",
            "2026-01-15 09:30:00": "2026-01-15",
            "15/01/2026 09:30": "2026-01-15",
        }
        for raw, expected in cases.items():
            r = self.analyze(f"Date,Description,Amount\n{raw},Lunch,150\n")
            self.assertEqual(r["transactions"][0]["date"], expected, raw)

    def test_mmdd_detected_when_day_order_impossible(self):
        r = self.analyze("Date,Description,Amount\n01/15/2026,Lunch,150\n")
        self.assertEqual(r["date_order"], "mmdd")
        self.assertEqual(r["transactions"][0]["date"], "2026-01-15")

    # 9. Ambiguous date formats are surfaced for user choice
    def test_ambiguous_dates_flagged(self):
        r = self.analyze("Date,Description,Amount\n05/02/2026,Lunch,150\n")
        self.assertTrue(r["date_ambiguous"])
        forced = csv_import.analyze_csv(data("Date,Description,Amount\n05/02/2026,Lunch,150\n"),
                                        dayfirst=False)
        self.assertEqual(forced["transactions"][0]["date"], "2026-05-02")

    # 6. Missing category and payment method columns
    def test_missing_category_and_payment_method(self):
        r = self.analyze("Date,Description,Amount\n2026-01-15,NETFLIX SUBSCRIPTION,649\n")
        tx = r["transactions"][0]
        self.assertEqual(tx["category"], "Subscriptions")  # inferred from description
        self.assertEqual(tx["payment_method"], "Cash")     # default
        r2 = self.analyze("Date,Description,Amount\n2026-01-15,MYSTERY SHOP,100\n")
        tx2 = r2["transactions"][0]
        self.assertEqual(tx2["status"], "review")
        self.assertTrue(tx2["ai_candidate"])

    # 7. Running balance column never mistaken for amount
    def test_balance_column_excluded(self):
        r = self.analyze(
            "Date,Description,Amount,Balance\n"
            "2026-01-15,Lunch,-150,4850\n"
        )
        self.assertEqual(r["mode"], "amount_signed")
        tx = r["transactions"][0]
        self.assertEqual(tx["amount"], 150.0)
        self.assertEqual(tx["type"], "expense")
        self.assertEqual(r["detected"].get("balance"), "Balance")

    # 8. Unrecognized columns are reported, not guessed
    def test_unrecognized_columns_reported(self):
        r = self.analyze(
            "Date,Description,Amount,Chq No,Segment Code\n"
            "2026-01-15,Lunch,150,00123,XYZ\n"
        )
        self.assertIn("Chq No", r["unrecognized"])
        self.assertIn("Segment Code", r["unrecognized"])

    # 10. Duplicate detection unchanged
    def test_duplicate_detection(self):
        parsed = csv_import.parse_csv_file(
            data("Date,Description,Amount\n2026-01-15,Lunch,150\n2026-01-16,Bus,50\n")
        )
        existing = [{"date": "2026-01-15", "amount": 150.0, "description": "Lunch at canteen"}]
        duplicates, unique = csv_import.detect_duplicates(parsed, existing)
        self.assertEqual(len(duplicates), 1)
        self.assertEqual(len(unique), 1)

    # 11. Malformed files explain themselves
    def test_malformed_files(self):
        r = self.analyze("completely,broken\nfile,without,consistent,columns\nx,y\n")
        self.assertFalse(r["ok"])
        self.assertTrue(r["reasons"])

        r2 = self.analyze("Date,Description,Amount\n")
        self.assertFalse(r2["ok"])
        self.assertIn("no data rows", r2["reasons"][0])

        r3 = csv_import.analyze_csv(b"\xff\xfe\x00garbage bytes \x81\x82 no csv here")
        self.assertFalse(r3["ok"])  # decodes as latin-1 at worst, then fails columns

    def test_failure_message_lists_detected_columns(self):
        r = self.analyze("Ref No,Chq No,Value Date\n1,2,3\n")
        self.assertFalse(r["ok"])
        joined = " ".join(r["reasons"])
        self.assertIn("Could not identify", joined)
        self.assertIn("Ref No", r["columns"])

    def test_manual_mapping_override(self):
        raw = data("When,What,How Much\n2026-01-15,Lunch,150\n")
        auto = csv_import.analyze_csv(raw)
        self.assertFalse(auto["ok"])  # When/What/How Much match no alias
        mapping = {"date": "When", "description": "What", "amount": "How Much"}
        manual = csv_import.analyze_csv(raw, mapping=mapping)
        self.assertTrue(manual["ok"])
        self.assertEqual(manual["transactions"][0]["amount"], 150.0)


class TestDescriptionAnalysis(unittest.TestCase):
    def test_rule_examples(self):
        cases = [
            ("SWIGGY ORDER 150", "expense", "Food"),
            ("UBER TRIP", "expense", "Transportation"),
            ("BMTC BUS PASS", "expense", "Transportation"),
            ("NETFLIX COM SUBSCRIPTION", "expense", "Subscriptions"),
            ("SPOTIFY PREMIUM", "expense", "Subscriptions"),
            ("AMAZON INDIA PMT", "expense", "Shopping"),
            ("FLIPKART PURCHASE", "expense", "Shopping"),
            ("SALARY CREDIT", "income", "Salary"),
            ("STIPEND RECEIVED", "income", "Salary"),
        ]
        for desc, tx_type, expected in cases:
            category, confident = csv_import.infer_category(desc, tx_type)
            self.assertEqual(category, expected, desc)
            self.assertTrue(confident, desc)

    def test_unknown_is_not_confident(self):
        category, confident = csv_import.infer_category("SOME RANDOM MERCHANT", "expense")
        self.assertEqual(category, "Other")
        self.assertFalse(confident)

    def test_sanitization_strips_account_numbers(self):
        cleaned = csv_import.sanitize_description_for_ai(
            "UPI/508123948571/ACCOUNT 9876543210/SWIGGY")
        self.assertNotIn("9876543210", cleaned)
        self.assertNotIn("508123948571", cleaned)
        self.assertIn("swiggy", cleaned)


class TestAIFallbackSafety(unittest.TestCase):
    def test_no_key_returns_empty(self):
        from modules.ai_exceptions import AIKeyMissingError

        def raise_missing():
            raise AIKeyMissingError()

        with patch("ai.ai_client.get_orchestrator", side_effect=raise_missing):
            self.assertEqual(csv_import.suggest_categories(["MYSTERY SHOP"]), {})

    def test_only_sanitized_descriptions_are_sent(self):
        fake = MagicMock()
        fake.generate_json.return_value = {"categories": {"mystery shop #": "Food"}}
        with patch("ai.ai_client.get_orchestrator", return_value=fake):
            out = csv_import.suggest_categories(["MYSTERY SHOP 498123948571"])
        prompt = fake.generate_json.call_args.args[0]
        self.assertEqual(out, {"MYSTERY SHOP 498123948571": "Food"})
        self.assertNotIn("498123948571", prompt)  # digits masked before sending

    def test_invalid_suggestions_rejected(self):
        fake = MagicMock()
        fake.generate_json.return_value = {"categories": {"mystery shop": "Rent Money"}}
        with patch("ai.ai_client.get_orchestrator", return_value=fake):
            self.assertEqual(csv_import.suggest_categories(["MYSTERY SHOP"]), {})

    def test_api_failure_degrades_quietly(self):
        fake = MagicMock()
        fake.generate_json.side_effect = RuntimeError("provider down")
        with patch("ai.ai_client.get_orchestrator", return_value=fake):
            self.assertEqual(csv_import.suggest_categories(["MYSTERY SHOP"]), {})


class TestTransferAndNaNHandling(AnalyzeCase):
    # The reported pollution: internal fund transfers must not count as income
    def test_internal_transfers_classified_as_transfer(self):
        r = self.analyze(
            "Date,Narration,Withdrawal Amt,Deposit Amt,Closing Balance\n"
            "01/08/2017,TRF FRM Indiaforensic SERVICES,,500000,600000\n"
            "18/07/2017,FDRL/INTERNAL FUND TRANSFE,,500000,100000\n"
            "16/06/2017,ATM WITHDRAWL,200,,9800\n"
        )
        transfer1, transfer2, atm = r["transactions"]
        self.assertEqual(transfer1["type"], "transfer")
        self.assertEqual(transfer1["category"], "Transfer")
        self.assertEqual(transfer2["type"], "transfer")
        # Phase 5 rule: ATM cash withdrawals are bank→cash transfers, not spending
        self.assertEqual(atm["type"], "transfer")
        self.assertTrue(any("transfer" in i.lower() for i in transfer1["issues"]))

    def test_transfer_out_narration_also_detected(self):
        r = self.analyze(
            "Date,Description,Amount\n2026-01-15,TRANSFER TO MY SAVINGS,-2000\n"
        )
        self.assertEqual(r["transactions"][0]["type"], "transfer")

    # The 'nan' descriptions in the user's imported rows
    def test_nan_cells_do_not_become_literal_descriptions(self):
        r = self.analyze(
            "Date,Description,Amount\n2015-10-29,,5000000\n"
        )
        tx = r["transactions"][0]
        self.assertEqual(tx["description"], "Imported transaction")
        self.assertEqual(tx["status"], "review")
        self.assertIn("Missing description in file", tx["issues"])


class TestSpendingReportFallback(unittest.TestCase):
    def test_empty_period_falls_back_to_all_time(self):
        from datetime import date
        from modules import intent_handler

        # Future period with no data at all
        action = intent_handler._spending_report(
            999999, {"date_from": "2030-01-01", "date_to": "2030-12-31"}
        )
        self.assertEqual(action["action"], "spending_report")


class TestImportWritesReal(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_p4fix_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        init_db()
        self.profile_id = profiles.complete_onboarding({
            "name": "Riya", "institution": None, "course": None, "no_fixed_income": True,
            "income_sources": [], "current_balance": 600.0, "savings_target": None,
            "min_balance": None, "spending_priorities": None, "financial_goals": None,
            "top_categories": None, "csv_pref": "import",
        })

    def tearDown(self):
        Config.DATABASE_DIR, Config.DATABASE_FILE = self._orig
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_import_persists_and_balance_updates(self):
        parsed = csv_import.parse_csv_file(data(
            "Date,Description,Debit,Credit\n"
            "2026-01-15,Salary,,5000\n"
            "2026-01-16,Lunch,150,\n"
        ))
        saved, errors = csv_import.import_transactions(parsed, self.profile_id)
        self.assertEqual(saved, 2, errors)
        rows = db_txns.list_transactions(self.profile_id)
        self.assertEqual(len(rows), 2)
        totals = db_txns.type_totals(self.profile_id)
        self.assertEqual(totals["income"][0], 5000.0)
        self.assertEqual(totals["expense"][0], 150.0)

    def test_import_validation_rejects_bad_rows(self):
        bad = [{"date": "2026-01-15", "description": "x", "amount": -5,
                "type": "expense", "category": "Food", "payment_method": "Cash"}]
        saved, errors = csv_import.import_transactions(bad, self.profile_id)
        self.assertEqual(saved, 0)
        self.assertTrue(errors)


if __name__ == "__main__":
    unittest.main()
