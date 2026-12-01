"""Phase 1 tests: database persistence and the onboarding state machine.

Run with:  python -m unittest discover -s tests -v
"""

import os
import shutil
import sqlite3
import tempfile
import unittest

from config import Config
from database.db import init_db
from database import profiles
from modules import onboarding_flow as flow


class TempDatabaseCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_test_")
        self._orig_dir = Config.DATABASE_DIR
        self._orig_file = Config.DATABASE_FILE
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        self.assertTrue(init_db())

    def tearDown(self):
        Config.DATABASE_DIR = self._orig_dir
        Config.DATABASE_FILE = self._orig_file
        shutil.rmtree(self.tmpdir, ignore_errors=True)


def full_answers(name="Riya"):
    return {
        "name": name,
        "institution": "Delhi University",
        "course": "B.Tech",
        "no_fixed_income": False,
        "income_sources": [
            {"type": "Monthly pocket money", "amount": 4000.0, "frequency": "Monthly",
             "expected_date": "2026-12-01", "description": None},
            {"type": "Freelancing income", "amount": None, "frequency": "Irregular",
             "expected_date": None, "description": "poster design"},
        ],
        "current_balance": 9750.5,
        "savings_target": 1500.0,
        "min_balance": 500.0,
        "spending_priorities": ["Food", "Education"],
        "financial_goals": "emergency fund",
        "top_categories": ["Entertainment", "Food"],
        "csv_pref": "import",
    }


class TestProfileDatabase(TempDatabaseCase):
    # 1. Creating a new student profile
    def test_create_new_profile(self):
        pid = profiles.complete_onboarding(full_answers())
        self.assertIsNotNone(pid)
        summary = profiles.get_profile_summary()
        self.assertEqual(summary["name"], "Riya")
        self.assertEqual(summary["institution"], "Delhi University")
        self.assertEqual(summary["course"], "B.Tech")

    # 2. Adding multiple income sources
    def test_multiple_income_sources(self):
        profiles.complete_onboarding(full_answers())
        sources = profiles.get_profile_summary()["income_sources"]
        self.assertEqual(len(sources), 2)
        by_type = {s["source_type"]: s for s in sources}
        self.assertEqual(by_type["Monthly pocket money"]["amount"], 4000.0)
        self.assertEqual(by_type["Monthly pocket money"]["frequency"], "monthly")
        self.assertEqual(by_type["Monthly pocket money"]["expected_date"], "2026-12-01")
        self.assertEqual(by_type["Freelancing income"]["frequency"], "irregular")
        self.assertIsNone(by_type["Freelancing income"]["amount"])

    # 3. Students with no fixed income are supported
    def test_no_fixed_income(self):
        answers = full_answers()
        answers["income_sources"] = []
        answers["no_fixed_income"] = True
        pid = profiles.complete_onboarding(answers)
        self.assertIsNotNone(pid)
        self.assertEqual(profiles.get_profile_summary()["income_sources"], [])

    # 4. Current available balance is stored independently of income
    def test_balance_independent_of_income(self):
        answers = full_answers()
        answers["income_sources"] = []
        answers["no_fixed_income"] = True
        profiles.complete_onboarding(answers)
        pref = profiles.get_profile_summary()["preference"]
        self.assertEqual(pref["current_balance"], 9750.5)
        # no income rows exist, so the balance cannot be derived from them
        conn = sqlite3.connect(Config.DATABASE_FILE)
        count = conn.execute("SELECT COUNT(*) FROM income_source").fetchone()[0]
        conn.close()
        self.assertEqual(count, 0)

    # 5. Financial preferences are saved
    def test_financial_preferences_saved(self):
        profiles.complete_onboarding(full_answers())
        pref = profiles.get_profile_summary()["preference"]
        self.assertEqual(pref["monthly_savings_target"], 1500.0)
        self.assertEqual(pref["minimum_balance"], 500.0)
        self.assertIn("Food", pref["spending_priorities"])
        self.assertIn("Entertainment", pref["top_categories"])
        self.assertEqual(pref["financial_goals"], "emergency fund")

    # 6. CSV import preference is saved
    def test_csv_preference_saved(self):
        profiles.complete_onboarding(full_answers())
        self.assertEqual(
            profiles.get_profile_summary()["preference"]["csv_import_preference"], "import"
        )
        answers = full_answers()
        answers["csv_pref"] = "fresh"
        profiles.complete_onboarding(answers)
        self.assertEqual(
            profiles.get_profile_summary()["preference"]["csv_import_preference"], "fresh"
        )

    # 7. Optional questions can be left out (NULLs)
    def test_optional_fields_may_be_none(self):
        answers = full_answers()
        for key in ("institution", "course", "savings_target", "min_balance",
                    "financial_goals", "top_categories"):
            answers[key] = None
        profiles.complete_onboarding(answers)
        summary = profiles.get_profile_summary()
        self.assertIsNone(summary["institution"])
        self.assertIsNone(summary["course"])
        pref = summary["preference"]
        for col in ("monthly_savings_target", "minimum_balance", "financial_goals",
                    "top_categories"):
            self.assertIsNone(pref[col])

    # 8. Incomplete onboarding can be resumed
    def test_resume_incomplete_onboarding(self):
        partial = {"name": "Riya", "institution": None, "course": None,
                   "income_sources": [], "no_fixed_income": False,
                   "balance_progress": None}
        self.assertTrue(profiles.save_onboarding_progress("balance", partial))
        status = profiles.get_onboarding_status()
        self.assertEqual(status["status"], "in_progress")
        self.assertEqual(status["current_step"], "balance")
        state = flow.state_from_answers(status["answers_json"], status["current_step"])
        self.assertEqual(state["step"], "balance")
        self.assertEqual(state["answers"]["name"], "Riya")
        self.assertEqual(state["history"][0]["step"], "name")
        # progress rows keep profile_id NULL until completion
        self.assertIsNone(status["profile_id"])

    # 9. Completing onboarding marks the status completed
    def test_completion(self):
        profiles.complete_onboarding(full_answers())
        status = profiles.get_onboarding_status()
        self.assertEqual(status["status"], "completed")
        self.assertIsNotNone(status["completed_at"])
        self.assertIsNotNone(status["profile_id"])

    # 10. Duplicate profiles are prevented
    def test_no_duplicate_profiles(self):
        pid1 = profiles.complete_onboarding(full_answers())
        pid2 = profiles.complete_onboarding(full_answers(name="riya"))  # same name, other case
        self.assertEqual(pid1, pid2)
        conn = sqlite3.connect(Config.DATABASE_FILE)
        count = conn.execute("SELECT COUNT(*) FROM student_profile").fetchone()[0]
        conn.close()
        self.assertEqual(count, 1)

    # 11. Re-running init_db preserves existing data
    def test_init_db_preserves_data(self):
        profiles.complete_onboarding(full_answers())
        self.assertTrue(init_db())
        self.assertTrue(init_db())
        summary = profiles.get_profile_summary()
        self.assertEqual(summary["name"], "Riya")
        self.assertEqual(len(summary["income_sources"]), 2)


class TestOnboardingFlow(unittest.TestCase):
    def answer_all(self, script):
        state = flow.initial_state()
        for step_id, value, skipped in script:
            self.assertEqual(state["step"], step_id, f"expected to be at {step_id}")
            error = flow.apply_answer(state, value, skipped=skipped)
            self.assertIsNone(error, f"unexpected error at {step_id}: {error}")
        return state

    def test_full_happy_path_reaches_review(self):
        state = self.answer_all([
            ("name", "Riya", False),
            ("institution", "DU", False),
            ("course", "B.Tech", False),
            ("income_intro", "Monthly pocket money", False),
            ("income_amount", 4000.0, False),
            ("income_frequency", "Monthly", False),
            ("income_date", "2026-12-01", False),
            ("income_desc", None, True),
            ("income_more", "No, that's all", False),
            ("balance", 9750.5, False),
            ("savings_target", 1500.0, False),
            ("min_balance", None, True),
            ("priorities", ["Food"], False),
            ("goals", None, True),
            ("top_categories", ["Food"], False),
            ("csv_pref", "No, I'll start fresh", False),
        ])
        self.assertEqual(state["step"], flow.REVIEW)
        answers = state["answers"]
        self.assertEqual(answers["name"], "Riya")
        self.assertEqual(len(answers["income_sources"]), 1)
        self.assertIsNone(answers["income_sources"][0]["description"])
        self.assertIsNone(answers["min_balance"])
        self.assertEqual(answers["csv_pref"], "fresh")

    def test_no_income_skips_to_balance(self):
        state = self.answer_all([
            ("name", "Aman", False),
            ("institution", None, True),
            ("course", None, True),
            ("income_intro", flow.NO_INCOME, False),
            ("balance", 250.0, False),
            ("savings_target", None, True),
            ("min_balance", None, True),
            ("priorities", ["Other"], False),
            ("goals", None, True),
            ("top_categories", None, True),
            ("csv_pref", "No, I'll start fresh", False),
        ])
        self.assertEqual(state["step"], flow.REVIEW)
        self.assertTrue(state["answers"]["no_fixed_income"])
        self.assertEqual(state["answers"]["income_sources"], [])

    def test_multiple_income_sources_via_loop(self):
        state = self.answer_all([
            ("name", "Sana", False),
            ("institution", None, True),
            ("course", None, True),
            ("income_intro", "Stipend or salary", False),
            ("income_amount", 8000.0, False),
            ("income_frequency", "Monthly", False),
            ("income_date", "2026-12-05", False),
            ("income_desc", None, True),
            ("income_more", "Yes, add another", False),
            ("income_intro", "Irregular income", False),
            ("income_amount", None, True),
            ("income_frequency", "Irregular", False),
            ("income_date", None, True),
            ("income_desc", "tutoring", False),
            ("income_more", "No, that's all", False),
            ("balance", 100.0, False),
            ("savings_target", None, True),
            ("min_balance", None, True),
            ("priorities", ["Food"], False),
            ("goals", None, True),
            ("top_categories", None, True),
            ("csv_pref", "No, I'll start fresh", False),
        ])
        sources = state["answers"]["income_sources"]
        self.assertEqual(len(sources), 2)
        self.assertIsNone(sources[1]["amount"])
        self.assertEqual(sources[1]["description"], "tutoring")

    def test_required_name_cannot_be_skipped(self):
        state = flow.initial_state()
        error = flow.apply_answer(state, None, skipped=True)
        self.assertIsNotNone(error)
        self.assertEqual(state["step"], "name")
        error = flow.apply_answer(state, "   ", skipped=False)
        self.assertIsNotNone(error)

    def test_back_and_reanswer(self):
        state = self.answer_all([
            ("name", "Riya", False),
            ("institution", "DU", False),
        ])
        flow.go_back(state)
        self.assertEqual(state["step"], "institution")
        flow.go_back(state)
        self.assertEqual(state["step"], "name")
        error = flow.apply_answer(state, "Riya2", skipped=False)
        self.assertIsNone(error)
        self.assertEqual(state["answers"]["name"], "Riya2")
        self.assertEqual(state["step"], "institution")
        self.assertEqual(len(state["history"]), 1)  # only the re-answered name is recorded

    def test_back_into_income_loop_restores_draft(self):
        state = self.answer_all([
            ("name", "Riya", False),
            ("institution", None, True),
            ("course", None, True),
            ("income_intro", "Monthly pocket money", False),
            ("income_amount", 4000.0, False),
            ("income_frequency", "Monthly", False),
            ("income_date", None, True),
            ("income_desc", None, True),
            ("income_more", "No, that's all", False),
            ("balance", 500.0, False),
        ])
        flow.go_back(state)  # back from savings? no: we are at savings_target
        self.assertEqual(state["step"], "balance")
        flow.go_back(state)
        self.assertEqual(state["step"], "income_more")
        self.assertIsNotNone(state["draft"])  # last source pulled back out of the list
        self.assertEqual(len(state["answers"]["income_sources"]), 0)

    def test_jump_to_section_for_edit(self):
        state = self.answer_all([
            ("name", "Riya", False),
            ("institution", "DU", False),
            ("course", None, True),
            ("income_intro", "Monthly pocket money", False),
            ("income_amount", 4000.0, False),
            ("income_frequency", "Monthly", False),
            ("income_date", None, True),
            ("income_desc", None, True),
            ("income_more", "No, that's all", False),
            ("balance", 500.0, False),
            ("savings_target", None, True),
            ("min_balance", None, True),
            ("priorities", ["Food"], False),
            ("goals", None, True),
            ("top_categories", None, True),
            ("csv_pref", "No, I'll start fresh", False),
        ])
        flow.jump_to_section(state, "Income")
        self.assertEqual(state["step"], "income_intro")
        self.assertEqual(state["answers"]["income_sources"], [])
        self.assertTrue(all(
            flow.STEP_BY_ID[h["step"]]["section"] != "Income" for h in state["history"]
        ))
        # other sections untouched for prefill
        self.assertEqual(state["answers"]["name"], "Riya")

    def test_delete_income_source(self):
        state = self.answer_all([
            ("name", "Riya", False),
            ("institution", None, True),
            ("course", None, True),
            ("income_intro", "Monthly pocket money", False),
            ("income_amount", 4000.0, False),
            ("income_frequency", "Monthly", False),
            ("income_date", None, True),
            ("income_desc", None, True),
            ("income_more", "Yes, add another", False),
            ("income_intro", "Freelancing income", False),
            ("income_amount", 900.0, False),
            ("income_frequency", "Irregular", False),
            ("income_date", None, True),
            ("income_desc", None, True),
            ("income_more", "No, that's all", False),
            ("balance", 500.0, False),
            ("savings_target", None, True),
            ("min_balance", None, True),
            ("priorities", ["Food"], False),
            ("goals", None, True),
            ("top_categories", None, True),
            ("csv_pref", "No, I'll start fresh", False),
        ])
        flow.delete_income_source(state, 0)
        sources = state["answers"]["income_sources"]
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["type"], "Freelancing income")

    def test_state_from_answers_rebuilds_transcript(self):
        state = flow.state_from_answers(
            __import__("json").dumps(full_answers()), "review"
        )
        self.assertEqual(state["step"], flow.REVIEW)
        self.assertEqual(state["answers"]["name"], "Riya")
        sections = [flow.STEP_BY_ID[h["step"]]["section"] for h in state["history"]]
        self.assertEqual(sections.count("Income"), 6 * 2)  # two sources, 5 steps + more
        self.assertIn("History", sections)

    def test_resume_mid_income_loop_restores_draft(self):
        state = flow.initial_state()
        for step_id, value in [
            ("name", "Riya"),
            ("institution", None),
            ("course", None),
        ]:
            flow.apply_answer(state, value, skipped=value is None)
        flow.apply_answer(state, "Monthly pocket money")
        flow.apply_answer(state, 4000.0)
        persisted = dict(state["answers"])
        resumed = flow.state_from_answers(
            __import__("json").dumps(persisted), state["step"]
        )
        self.assertEqual(resumed["step"], "income_frequency")
        self.assertIsNotNone(resumed["draft"])
        self.assertEqual(resumed["draft"]["amount"], 4000.0)
        self.assertNotIn("_draft", resumed["answers"])

    def test_resume_mid_income_loop_without_draft_falls_back_to_intro(self):
        answers = {"name": "Riya", "income_sources": [], "no_fixed_income": False}
        resumed = flow.state_from_answers(
            __import__("json").dumps(answers), "income_amount"
        )
        self.assertEqual(resumed["step"], "income_intro")


if __name__ == "__main__":
    unittest.main()
