"""Typed exceptions for the AI layer (Phase 3).

Every exception carries a user-safe `user_message` plus technical detail for
logs. The UI shows user_message only — stack traces never reach the page.
"""


class AIError(Exception):
    def __init__(self, user_message, detail=None):
        super().__init__(user_message)
        self.user_message = user_message
        self.detail = detail

    def __str__(self):
        # str() is what accidentally-logged or accidentally-rendered text becomes:
        # always the user-safe message. Provider internals stay in .detail for logs.
        return self.user_message


class AIKeyMissingError(AIError):
    def __init__(self, detail=None):
        super().__init__(
            "No AI API key configured. Copy .env.example to .env and set AI_API_KEY "
            "(legacy GOOGLE_API_KEY also works), then restart the app.",
            detail,
        )


class AIConfigurationError(AIError):
    def __init__(self, user_message, detail=None):
        super().__init__(user_message, detail)

    @classmethod
    def missing_key(cls):
        return cls(AIKeyMissingError().user_message)


class AIKeyInvalidError(AIError):
    def __init__(self, detail=None):
        super().__init__(
            "Your AI provider rejected the API key. Please check AI_API_KEY in your .env file.",
            detail,
        )


class AIAPIError(AIError):
    def __init__(self, detail=None):
        super().__init__(
            "I couldn't reach the finance service right now — please try again in a moment.",
            detail,
        )


class AIResponseParseError(AIError):
    def __init__(self, detail=None):
        super().__init__(
            "The assistant's reply came back in an unexpected format. "
            "Please rephrase and try again.",
            detail,
        )


class ContractValidationError(AIResponseParseError):
    pass
