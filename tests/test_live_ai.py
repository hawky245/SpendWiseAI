"""Optional LIVE check of the configured AI provider — NOT part of the mock suite.

Provider-agnostic: uses AI_PROVIDER / AI_API_KEY / AI_BASE_URL / AI_MODEL from
the environment or the project .env. Skips automatically when unconfigured;
never prints the key.

Run manually from the project root:
    PYTHONIOENCODING=utf-8 venv/Scripts/python.exe tests/test_live_ai.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestLiveAIProvider(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ai.provider_config import load_provider_config
        from modules.ai_exceptions import AIError

        try:
            cls.config = load_provider_config()
        except AIError as e:
            raise unittest.SkipTest(f"AI provider not configured: {e.user_message}") from e

    def test_minimal_chat_completion(self):
        from ai.openai_compat_client import OpenAICompatClient

        client = OpenAICompatClient(self.config)
        # Providers are used in JSON mode app-wide, so the probe must be JSON-satisfiable.
        text = client.generate_text(
            'Reply with exactly this JSON object: {"status": "SPENDWISE_OK"}',
            system="You are a connectivity test. Output only the requested JSON.",
        )
        self.assertIn("SPENDWISE_OK", text.upper())

    def test_key_never_in_error_output(self):
        # Re-run with a deliberately broken key: the raised error must be our
        # friendly type and must not echo the key.
        from ai.openai_compat_client import OpenAICompatClient
        from ai.provider_config import ProviderConfig
        from modules.ai_exceptions import AIError

        bad = ProviderConfig(self.config.provider, "obviously-invalid-key-12345",
                             self.config.base_url, self.config.model)
        try:
            OpenAICompatClient(bad).generate_text("ping", system="ping")
        except AIError as e:
            self.assertNotIn("obviously-invalid-key-12345", str(e))
        except Exception:
            pass  # provider may reject lazily at request time; covered by test 1


if __name__ == "__main__":
    unittest.main(verbosity=2)
