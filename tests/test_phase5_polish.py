"""Phase 5 polish regression tests: icon rendering, description cleanup,
insight reliability and category coverage. Offline only.
"""

import datetime
import glob
import os
import re
import shutil
import tempfile
import unittest

from config import Config
from database.db import init_db
from database import profiles
from modules import csv_import
from modules import insights as ins
from modules import transaction_manager as tm
from modules.descriptions import clean_for_display

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestIconRendering(unittest.TestCase):
    # 1. No underscore-format or malformed icon tokens anywhere in the source
    def test_no_malformed_icon_strings_in_source(self):
        offenders = []
        for path in [os.path.join(ROOT, "app.py")] + glob.glob(os.path.join(ROOT, "ui", "*.py")) \
                + glob.glob(os.path.join(ROOT, "modules", "*.py")) \
                + glob.glob(os.path.join(ROOT, "ai", "*.py")):
            src = open(path, encoding="utf-8").read()
            for token in re.findall(r":material[_/][a-z0-9_]+:?", src):
                if not re.fullmatch(r":material/[a-z0-9_]+:", token):
                    offenders.append((os.path.basename(path), token))
        self.assertEqual(offenders, [])

    def test_all_icon_names_valid_for_installed_streamlit(self):
        from streamlit.string_util import validate_material_icon

        names = set()
        for path in [os.path.join(ROOT, "app.py")] + glob.glob(os.path.join(ROOT, "ui", "*.py")) \
                + glob.glob(os.path.join(ROOT, "modules", "*.py")):
            names.update(re.findall(r":material/([a-z0-9_]+):", open(path, encoding="utf-8").read()))
        self.assertTrue(names)
        for name in names:
            validate_material_icon(f":material/{name}:")  # raises on invalid

    # 2. Insight cards embed Unicode glyphs, never raw :material/...: HTML text
    def test_insight_card_icons_have_html_safe_mapping(self):
        from ui.insights import _icon_for_html

        self.assertEqual(_icon_for_html(":material/trending_up:"), "📈")
        self.assertEqual(_icon_for_html(":material/calendar_today:"), "📅")
        self.assertEqual(_icon_for_html(":material/event:"), "🗓️")
        self.assertEqual(_icon_for_html(":material/store:"), "🏪")
        self.assertEqual(_icon_for_html(":material/category:"), "🗂️")
        # unknown icons still yield a glyph, never the raw token
        self.assertNotIn(":", _icon_for_html(":material/nonexistent_icon:"))

    def test_card_html_does_not_interpolate_raw_token(self):
        src = open(os.path.join(ROOT, "ui", "insights.py"), encoding="utf-8").read()
        self.assertNotIn("{insight['icon']}", src)


class TestDescriptionCleanup(unittest.TestCase):
    def test_strips_payment_noise_only_at_the_end(self):
        self.assertEqual(clean_for_display("New Pair Headphones All Done Through"),
                         "New Pair Headphones")
        self.assertEqual(clean_for_display("Groceries done via"), "Groceries")
        self.assertEqual(clean_for_display("Ticket booked using"), "Ticket booked")

    def test_preserves_meaningful_descriptions(self):
        for text in ["UPI/Swiggy/Order 4821", "Nearest by metro station",
                     "AMAZON INDIA PURCHASE", "UPI/Refund Amazon", ""]:
            self.assertEqual(clean_for_display(text), text or "")

    def test_never_returns_empty_for_noise_only(self):
        self.assertEqual(clean_for_display("all done through"), "all done through")


class TestInsightReliability(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="spendwise_p5polish_")
        self._orig = (Config.DATABASE_DIR, Config.DATABASE_FILE)
        Config.DATABASE_DIR = self.tmpdir
        Config.DATABASE_FILE = os.path.join(self.tmpdir, "spendwise.db")
        init_db()
        self.profile_id = profiles.complete_onboarding({
            "name": "Iris", "institution": None, "course": None, "no_fixed_income": True,
            "income_sources": [], "current_balance": 600.0, "savings_target": None,
            "min_balance": None, "spending_priorities": None, "financial_goals": None,
            "top_categories": None, "csv_pref": None,
        })
        self.month = datetime.date.today().strftime("%Y-%m")

    def tearDown(self):
        Config.DATABASE_DIR, Config.DATABASE_FILE = self._orig
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def add(self, amount, day, description="x"):
        tm.create(self.profile_id, "expense", amount, description, "Other",
                  f"{self.month}-{day:02d}", "Cash")

    def titles(self):
        return {i["title"] for i in ins.generate_insights(self.profile_id, self.month)}

    def test_single_large_transaction_is_not_called_a_habit(self):
        self.add(9999.0, 5, "One Big Purchase")
        titles = self.titles()
        self.assertIn("Not Enough Data Yet", titles)
        self.assertNotIn("Highest Spending Day", titles)
        self.assertNotIn("Most Expensive Weekday", titles)
        self.assertNotIn("Peak Spending Day", titles)

    def test_sufficient_data_wording(self):
        # 5 expenses: one dominant day, two occurrences of the same weekday
        self.add(4000.0, 3, "Rent share")   # 3 = depending on year, weekday varies
        self.add(200.0, 4, "Canteen lunch")
        self.add(150.0, 10, "Bus pass")
        self.add(180.0, 17, "Bus pass")
        self.add(90.0, 24, "Snacks")
        items = {i["title"]: i["message"] for i in ins.generate_insights(self.profile_id, self.month)}
        self.assertIn("Highest Spending Day", items)
        self.assertIn("not necessarily", items["Highest Spending Day"].lower())
        # weekday insight must speak of averages across occurrences, if present
        if "Most Expensive Weekday" in items:
            self.assertIn("average", items["Most Expensive Weekday"].lower())
        self.assertNotIn("Peak Spending Day", items)

    def test_merchant_claim_needs_repetition(self):
        self.add(100.0, 2, "Corner store")
        self.add(120.0, 9, "Corner store")
        self.add(80.0, 15, "Other shop")
        self.add(60.0, 20, "Snacks")
        items = {i["title"]: i["message"] for i in ins.generate_insights(self.profile_id, self.month)}
        self.assertIn("Most Frequent Merchant", items)
        self.assertIn("2", items["Most Frequent Merchant"])


class TestCategoryCoverage(unittest.TestCase):
    def test_csv_rules_headphones_and_playstore(self):
        self.assertEqual(csv_import.infer_category("NEW PAIR OF HEADPHONES", "expense"),
                         ("Shopping", True))
        self.assertEqual(csv_import.infer_category("UPI/GOOGLE PLAY", "expense"),
                         ("Entertainment", True))

    def test_chat_parser_headphones_and_play(self):
        from modules.transaction_parser import parse_transactions

        r = parse_transactions("bought headphones for 1500")
        self.assertEqual(r["items"][0]["category"], "Shopping")
        r = parse_transactions("spent 300 on google play")
        self.assertEqual(r["items"][0]["category"], "Entertainment")

    def test_unknown_merchants_stay_other_not_forced(self):
        category, confident = csv_import.infer_category("XYZ TRADING CO 9182", "expense")
        self.assertEqual((category, confident), ("Other", False))


if __name__ == "__main__":
    unittest.main()
