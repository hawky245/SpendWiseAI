"""AIOrchestrator: the only module the app talks to for AI (provider-independent).

Delegates transport to ai/openai_compat_client (any OpenAI-compatible
provider: NVIDIA NIM, OpenAI, Gemini, Groq, OpenRouter, custom) and keeps the
Phase 3 behaviour identical: system prompts, the intent contract, one retry
on transient/parse failure, and validation through ai_contracts so a bad
reply can never crash the app or leak provider objects.
"""

import datetime
import json

import streamlit as st

from ai import prompts
from ai.openai_compat_client import OpenAICompatClient
from ai.provider_config import load_provider_config
from modules.ai_contracts import validate_contract
from modules.ai_exceptions import AIAPIError, AIResponseParseError
import re

_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)


def _parse_json_loose(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        pass
    match = _JSON_BLOCK.search(text or "")
    if match:
        try:
            return json.loads(match.group(0))
        except ValueError:
            pass
    raise AIResponseParseError(detail="response was not JSON")


class AIOrchestrator:
    def __init__(self, config=None, client=None):
        """client: anything with generate_text(prompt, system, history) -> str.
        Tests inject a fake; production uses OpenAICompatClient."""
        self.config = config or load_provider_config()
        self._client = client if client is not None else OpenAICompatClient(self.config)

    # ------------------------------------------------------------------ chat

    def process_message(self, user_text, history=None, profile_name="friend"):
        """Return a validated intent contract for the user's message."""
        system = prompts.chat_system_prompt(
            datetime.date.today().isoformat(), profile_name
        )
        raw = self._generate_json(
            f"User message:\n{user_text}\n\nReturn the intent contract JSON.",
            system=system,
            history=history,
        )
        return validate_contract(raw)

    def generate_insights(self, figures_text):
        """Return {"summary": str, "insights": [str, ...]} or raise AIResponseParseError."""
        raw = self._generate_json(
            f"Real figures from the user's ledger:\n{figures_text}\n\nReturn the insights JSON.",
            system=prompts.insights_system_prompt(),
        )
        if not isinstance(raw, dict) or not isinstance(raw.get("insights"), list):
            raise AIResponseParseError(detail="insights payload missing 'insights' list")
        return {
            "summary": str(raw.get("summary") or ""),
            "insights": [str(item) for item in raw["insights"][:4]],
        }

    def generate_json(self, prompt, system, history=None):
        """Public helper for non-chat structured calls (e.g. CSV category suggestions)."""
        return self._generate_json(prompt, system=system, history=history)

    def get_financial_advice(self, figures_text, user_question, history=None,
                             profile_name="friend"):
        """Return financial advice JSON or raise AIResponseParseError."""
        raw = self._generate_json(
            f"Real figures from the user's ledger:\n{figures_text}\n\n"
            f"User's question: {user_question}\n\nReturn the financial advice JSON.",
            system=prompts.financial_advice_system_prompt(
                datetime.date.today().isoformat(),
                profile_name
            ),
            history=history,
        )
        if not isinstance(raw, dict):
            raise AIResponseParseError(detail="advice payload not a dict")
        return {
            "reply": str(raw.get("reply") or ""),
            "recommendations": [str(r) for r in (raw.get("recommendations") or [])],
            "warnings": [str(w) for w in (raw.get("warnings") or [])],
            "calculations": raw.get("calculations") or {},
        }

    def narrate_analysis(self, kind, computed_analysis_text, profile_name="friend",
                         history=None):
        """Ask the provider to explain figures Python already computed.

        Returns {"reply", "recommendations", "warnings"}; an empty reply means the
        caller should fall back to its own deterministic wording.
        """
        raw = self._generate_json(
            f"Computed analysis ({kind}) — these numbers and this verdict are final:\n"
            f"{computed_analysis_text}\n\nReturn the narration JSON.",
            system=prompts.analysis_narration_system_prompt(
                datetime.date.today().isoformat(), profile_name, kind
            ),
            history=history,
        )
        if not isinstance(raw, dict):
            raise AIResponseParseError(detail="narration payload not a dict")
        return {
            "reply": str(raw.get("reply") or "").strip(),
            "recommendations": [str(r) for r in (raw.get("recommendations") or [])][:3],
            "warnings": [str(w) for w in (raw.get("warnings") or [])][:3],
        }

    def get_spending_analysis(self, figures_text, focus, history=None,
                              profile_name="friend"):
        """Return spending analysis JSON or raise AIResponseParseError."""
        raw = self._generate_json(
            f"Real figures from the user's ledger:\n{figures_text}\n\n"
            f"Analysis focus: {focus}\n\nReturn the spending analysis JSON.",
            system=prompts.spending_analysis_system_prompt(
                datetime.date.today().isoformat(),
                profile_name
            ),
            history=history,
        )
        if not isinstance(raw, dict):
            raise AIResponseParseError(detail="analysis payload not a dict")
        return {
            "reply": str(raw.get("reply") or ""),
            "confirmed_patterns": [str(p) for p in (raw.get("confirmed_patterns") or [])],
            "possible_patterns": [str(p) for p in (raw.get("possible_patterns") or [])],
            "insufficient_data": [str(i) for i in (raw.get("insufficient_data") or [])],
            "key_numbers": raw.get("key_numbers") or {},
            "recommendations": [str(r) for r in (raw.get("recommendations") or [])],
        }

    # ------------------------------------------------------------- internals

    def _generate_json(self, prompt, system, history=None, retries=1):
        last_error = None
        for attempt in range(retries + 1):
            try:
                text = self._client.generate_text(prompt, system=system, history=history)
                return _parse_json_loose(text)
            except AIAPIError as e:
                if not _retryable(e) or attempt >= retries:
                    raise
                last_error = e
            except AIResponseParseError as e:
                if attempt >= retries:
                    raise
                last_error = e
        raise last_error or AIAPIError()


_TRANSIENT_MARKERS = ("rate", "timeout", "timed out", "connection", "overloaded",
                      "temporarily", "unavailable", "429", "500", "502", "503", "504")


def _retryable(error):
    """Classify on the technical detail, never on AIError.__str__.

    `str(AIError)` is the user-safe message and deliberately carries no provider
    internals, so matching on it would miss the SDK's own wording — including
    "Request timed out", which does not contain "timeout".
    """
    message = f"{error.detail or ''} {error}".lower()
    return any(marker in message for marker in _TRANSIENT_MARKERS)


@st.cache_resource(show_spinner=False)
def get_orchestrator():
    """One shared orchestrator per session process. Raises when config/key is missing."""
    return AIOrchestrator()
