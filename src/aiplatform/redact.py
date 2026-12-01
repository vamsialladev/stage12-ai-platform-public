"""Masks secrets in text before it is stored. Used for the answer records of a live run (registration 006).

It masks the configured secret values themselves and anything shaped like a provider key or a bearer token. It is
a backstop for stored model answers, not a general PII filter.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

MASK = "[redacted]"

# Provider-key shapes (Anthropic, OpenAI-style, AWS access key ids, GitHub tokens) and bearer tokens.
_SHAPES = (
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/\-]{16,}=*"),
)
# A value shorter than this is not treated as a secret: masking it would blank ordinary words.
MIN_SECRET_LENGTH = 8


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    """``text`` with every given secret value and every key-shaped string replaced by a fixed mask."""
    for secret in secrets:
        if len(secret) >= MIN_SECRET_LENGTH:
            text = text.replace(secret, MASK)
    for shape in _SHAPES:
        text = shape.sub(MASK, text)
    return text
