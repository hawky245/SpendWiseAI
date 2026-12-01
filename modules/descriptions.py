"""Display-time description cleanup.

Stored transaction descriptions are never modified — this module only
strips payment-processing noise ("all done through", trailing "via/using/
by/through") when descriptions are shown in analytics or insight text.
"""

import re

_TRAILING_NOISE = re.compile(
    r"(\s+(?:all\s+)?(?:done\s+)?(?:through|via|using|by|paid))+$",
    re.IGNORECASE,
)

_NOISE_WORDS = {"all", "done", "through", "via", "using", "by", "paid",
                "all done", "all done through", "done through"}


def clean_for_display(description: str) -> str:
    if not description:
        return description
    cleaned = _TRAILING_NOISE.sub("", str(description).strip())
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" -,.")
    # Never leave behind a bare noise word — keep the original instead.
    if not cleaned or cleaned.lower() in _NOISE_WORDS:
        return description
    return cleaned
