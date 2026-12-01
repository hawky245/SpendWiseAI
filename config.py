import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


class Config:
    APP_NAME = "SpendWise AI"
    APP_TAGLINE = "Your personal student finance assistant."

    DATABASE_DIR = os.path.join(BASE_DIR, "database")
    DATABASE_FILE = os.path.join(DATABASE_DIR, "spendwise.db")

    # Theme colours
    BG_COLOR = "#0B1220"
    SIDEBAR_COLOR = "#111827"
    ACCENT_COLOR = "#14B8A6"
    PRIMARY_TEXT = "#FFFFFF"
    SECONDARY_TEXT = "#94A3B8"

    @classmethod
    def load_dotenv(cls):
        try:
            from dotenv import load_dotenv

            load_dotenv(os.path.join(BASE_DIR, ".env"))
        except ImportError:
            pass
