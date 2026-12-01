"""OpenAI-compatible chat client — the single place provider quirks live.

Works against any endpoint exposing `POST {base_url}/chat/completions`
(NVIDIA NIM, OpenAI, Gemini's OpenAI-compatible endpoint, Groq, OpenRouter,
custom). JSON mode (`response_format`) is requested but NOT assumed: if the
provider rejects it, the request is transparently retried without it and the
caller's loose JSON extraction copes.

Raises only the app's ai_exceptions — openai SDK types never escape.
"""

import os
import re

import openai

from modules.ai_exceptions import (
    AIAPIError,
    AIConfigurationError,
    AIKeyInvalidError,
    AIKeyMissingError,
)


def _timeout_seconds():
    try:
        return max(5.0, float(os.getenv("AI_TIMEOUT_SECONDS", "90")))
    except ValueError:
        return 90.0


class _UnsupportedParameter(Exception):
    """Internal signal: retry the request without the optional parameter."""


def _rejects_param(message: str, param: str) -> bool:
    message = message.lower()
    return param in message and any(
        word in message
        for word in ("unsupported", "unknown", "unrecognized", "not supported", "invalid")
    )


class OpenAICompatClient:
    def __init__(self, config, client=None):
        self.config = config
        if client is not None:
            self._client = client
            return
        if not config.api_key:
            raise AIKeyMissingError()
        try:
            self._client = openai.OpenAI(
                api_key=config.api_key,
                base_url=config.base_url,
                timeout=_timeout_seconds(),
                max_retries=1,
            )
        except Exception as e:
            # Client construction fails on endpoint/URL problems far more often than on
            # a rejected key — don't blame the key when we don't know that's the cause.
            raise AIConfigurationError(
                user_message="The AI provider could not be reached with this "
                             "AI_BASE_URL configuration.",
                detail=str(e),
            ) from e

    def generate_text(self, prompt, system, history=None):
        messages = [{"role": "system", "content": system}]
        for message in (history or [])[-8:]:
            role = "assistant" if message.get("role") == "assistant" else "user"
            text = str(message.get("content") or "").strip()
            if text:
                messages.append({"role": role, "content": text})
        messages.append({"role": "user", "content": prompt})

        kwargs = {"model": self.config.model, "messages": messages, "temperature": 0.2}
        try:
            return self._create({**kwargs, "response_format": {"type": "json_object"}})
        except _UnsupportedParameter:
            return self._create(kwargs)

    def _create(self, kwargs):
        try:
            response = self._client.chat.completions.create(**kwargs)
        except openai.AuthenticationError as e:
            raise AIKeyInvalidError(detail=str(e)) from e
        except (openai.RateLimitError, openai.APITimeoutError, openai.APIConnectionError) as e:
            raise AIAPIError(detail=str(e)) from e
        except openai.BadRequestError as e:
            if "response_format" in kwargs and _rejects_param(str(e), "response_format"):
                raise _UnsupportedParameter() from e
            raise AIAPIError(detail=str(e)) from e
        except openai.APIStatusError as e:
            raise AIAPIError(detail=str(e)) from e
        except openai.APIError as e:
            raise AIAPIError(detail=str(e)) from e
        except TypeError as e:  # SDK-level rejection of an optional kwarg
            if "response_format" in kwargs and re.search("response_format", str(e)):
                raise _UnsupportedParameter() from e
            raise AIAPIError(detail=str(e)) from e

        try:
            text = response.choices[0].message.content
        except (AttributeError, IndexError) as e:
            raise AIAPIError(detail=f"unexpected response shape: {e}") from e
        if not text:
            raise AIAPIError(detail="empty response from the model")
        return text
