"""API key discovery for SpendWise AI.

Search order (per project rules): OS environment first, then the project
root .env, then .streamlit/secrets.toml. AI_API_KEY is the provider-neutral
name; GOOGLE_API_KEY / GEMINI_API_KEY remain as legacy fallbacks. The key
value is never logged or surfaced in messages or exceptions.
"""

import os

from config import Config

_ENV_VARS = ("AI_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY")


def load_key():
    """Return the configured provider API key string, or None if it isn't set."""
    for var in _ENV_VARS:
        value = os.environ.get(var)
        if value and value.strip():
            return value.strip()

    # .env in the project root (no-op if python-dotenv or the file is absent).
    Config.load_dotenv()
    for var in _ENV_VARS:
        value = os.environ.get(var)
        if value and value.strip():
            return value.strip()

    try:
        import streamlit as st

        for var in _ENV_VARS:
            value = st.secrets.get(var)
            if value and str(value).strip():
                return str(value).strip()
    except Exception:
        # Missing/invalid secrets.toml or no ScriptRunContext: not an error here.
        pass

    return None
