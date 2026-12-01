"""Mock token counting: one token per whitespace-separated word.

Real providers report their own usage. This counter exists for the mock providers and for the gateway's
worst-case estimate before a call (ADR 0003). It is not a real tokenizer.
"""

from __future__ import annotations

from collections.abc import Iterable


def count_tokens(text: str) -> int:
    return len(text.split())


def count_all(texts: Iterable[str]) -> int:
    return sum(count_tokens(text) for text in texts)


# Allowance for what a real provider adds around the text: role markers per message and the request framing.
PER_MESSAGE_ALLOWANCE = 8
PER_REQUEST_ALLOWANCE = 32


def upper_bound_all(texts: Iterable[str]) -> int:
    """A deliberately high estimate for real providers: one token per UTF-8 byte, plus an allowance.

    A byte-pair token covers at least one byte, so text can never be more tokens than bytes. The worst-case cost
    reserved before a live call uses this, so that a cap check errs on the side of refusing. It is not a
    tokenizer: real usage comes from the provider's response.
    """
    return PER_REQUEST_ALLOWANCE + sum(len(text.encode("utf-8")) + PER_MESSAGE_ALLOWANCE for text in texts)
