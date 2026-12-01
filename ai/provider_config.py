"""Provider-independent AI configuration (refactor: model independence).

Everything comes from the environment / project .env — no keys or model names
in code:

    AI_PROVIDER   nvidia | openai | gemini | groq | openrouter | custom
    AI_API_KEY    provider key (legacy fallback: GOOGLE_API_KEY / GEMINI_API_KEY)
    AI_BASE_URL   OpenAI-compatible base URL (defaults per provider)
    AI_MODEL      provider model id (defaults per provider where sensible)

All supported providers speak the OpenAI chat-completions interface; provider
quirks live in ai/openai_compat_client.py, never in app code.
"""

import os
from dataclasses import dataclass, field
from typing import Optional

from ai.api_keys import load_key
from config import Config
from modules.ai_exceptions import AIConfigurationError

# provider -> (default base_url, default model or None meaning "must set AI_MODEL")
PROVIDER_DEFAULTS = {
    "nvidia": ("https://integrate.api.nvidia.com/v1", None),
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/", "gemini-2.5-flash"),
    "groq": ("https://api.groq.com/openai/v1", "llama-3.3-70b-versatile"),
    "openrouter": ("https://openrouter.ai/api/v1", None),
    "custom": (None, None),
}

_ALIASES = {"nim": "nvidia", "nv": "nvidia", "google": "gemini", "openai_compatible": "custom"}


@dataclass
class ProviderConfig:
    provider: str
    api_key: Optional[str] = field(repr=False, default=None)  # never printed/logged
    base_url: str = ""
    model: str = ""

    def masked_summary(self):
        return {
            "provider": self.provider,
            "base_url": self.base_url,
            "model": self.model,
            "key_configured": bool(self.api_key),
        }


def _normalise_provider(raw: str) -> str:
    provider = (raw or "nvidia").strip().lower()
    provider = _ALIASES.get(provider, provider)
    if provider not in PROVIDER_DEFAULTS:
        raise AIConfigurationError(
            f"Unknown AI_PROVIDER '{raw}'. Supported: {', '.join(sorted(PROVIDER_DEFAULTS))}."
        )
    return provider


def load_provider_config() -> ProviderConfig:
    # Read .env first so provider/base-url/model are visible via os.environ;
    # load_key() re-invokes dotenv, but ordering here must not depend on it.
    Config.load_dotenv()
    provider = _normalise_provider(os.getenv("AI_PROVIDER", "nvidia"))
    default_base, default_model = PROVIDER_DEFAULTS[provider]

    base_url = os.getenv("AI_BASE_URL", "").strip() or default_base
    if not base_url:
        raise AIConfigurationError(
            f"AI_PROVIDER={provider} needs AI_BASE_URL (the endpoint is not known by default)."
        )

    api_key = load_key()
    if not api_key:
        # Report the key first: without it no model choice can help the user.
        raise AIConfigurationError.missing_key()

    model = os.getenv("AI_MODEL", "").strip() or default_model
    if not model:
        raise AIConfigurationError(
            f"Set AI_MODEL for provider '{provider}' — no safe default applies."
        )

    return ProviderConfig(provider=provider, api_key=api_key, base_url=base_url, model=model)


def describe_config() -> dict:
    """Non-raising status snapshot for the Settings page (never exposes the key)."""
    try:
        return {"configured": True, **load_provider_config().masked_summary()}
    except AIConfigurationError as e:
        raw = (os.getenv("AI_PROVIDER", "nvidia").strip().lower())
        provider = _ALIASES.get(raw, raw)
        if provider not in PROVIDER_DEFAULTS:
            provider = "nvidia"
        default_base, default_model = PROVIDER_DEFAULTS[provider]
        return {
            "configured": False,
            "reason": e.user_message,
            "provider": provider,
            "base_url": os.getenv("AI_BASE_URL", "").strip() or default_base or "",
            "model": os.getenv("AI_MODEL", "").strip() or default_model or "",
            "key_configured": load_key() is not None,
        }
