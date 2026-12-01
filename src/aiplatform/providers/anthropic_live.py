"""Live provider: Anthropic's Messages API behind the gateway's provider port.

Not used by any test run against the network. The unit tests drive it with a fake client. A real call happens only
from ``scripts/live_smoke.py`` and later live runs, each behind a spend cap and the owner's approval.

Choices that matter for spend accounting:

* ``max_retries=0``: the gateway does its own failover, and a silent SDK retry could bill twice for one reservation.
* Prompt caching is not requested. The triage prompt is far below the provider's minimum cacheable size, so a
  cache marker would do nothing. Cache reads are still read from usage if the provider reports any.
* Thinking is turned off where the model allows it, so ``max_tokens`` bounds the billed output of a short answer.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any, Protocol, cast

import anthropic

from aiplatform.providers.base import (
    AUTH,
    BAD_REQUEST,
    RATE_LIMITED,
    SERVER_ERROR,
    TIMEOUT,
    UNAVAILABLE,
    ProviderError,
    ProviderRequest,
    ProviderResponse,
)

PROVIDER_NAME = "anthropic"
TIMEOUT_SECONDS = 30.0

# Extra request fields per model id. Claude Haiku 5.5 thinks by default (adaptive); for a one-line JSON label that
# would spend output tokens on reasoning and cut the answer off at max_tokens. Claude Haiku 4.5 does not think
# unless asked, and it rejects the effort field.
MODEL_OPTIONS: Mapping[str, Mapping[str, Any]] = {
    "claude-haiku-5-5": {"thinking": {"type": "disabled"}, "output_config": {"effort": "low"}},
    "claude-haiku-4-5": {},
}


# Answer prefill per model id: the start of the answer, sent as a final assistant turn and put back in front of
# the returned text. Claude Haiku 4.5 wrapped 13 of 15 answers in a code fence even when told not to
# (results/live/smoke-20261129T232919Z.md); starting its answer with "{" leaves it nothing to wrap. This makes the
# deployment of that model JSON-only, which is what every task in this stage is. Claude Haiku 5.5 rejects a
# prefill with a 400 and does not need one. Registered in gate/registration-005-raw-json-option.md.
MODEL_PREFILL: Mapping[str, str] = {"claude-haiku-4-5": "{"}


class _Messages(Protocol):
    def create(self, *args: Any, **kwargs: Any) -> Any: ...


class MessagesClient(Protocol):
    @property
    def messages(self) -> _Messages: ...


def make_client(api_key: str) -> MessagesClient:
    """The real SDK client. The key is passed in by the caller, which read it from the environment."""
    return cast(MessagesClient, anthropic.Anthropic(api_key=api_key, timeout=TIMEOUT_SECONDS, max_retries=0))


def error_kind(exc: Exception) -> str:
    """Map an SDK exception to the gateway's failure kinds. Most specific first."""
    if isinstance(exc, anthropic.APITimeoutError):
        return TIMEOUT
    if isinstance(exc, anthropic.APIConnectionError):
        return UNAVAILABLE
    if isinstance(exc, anthropic.RateLimitError):
        return RATE_LIMITED
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return AUTH
    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code == 408:
            return TIMEOUT
        if exc.status_code == 529:
            return UNAVAILABLE
        if exc.status_code >= 500:
            return SERVER_ERROR
        return BAD_REQUEST
    return SERVER_ERROR


def _int(value: object) -> int:
    return value if isinstance(value, int) else 0


class AnthropicProvider:
    name = PROVIDER_NAME

    def __init__(
        self,
        client: MessagesClient,
        options: Mapping[str, Mapping[str, Any]] = MODEL_OPTIONS,
        prefill: Mapping[str, str] = MODEL_PREFILL,
    ) -> None:
        self._client = client
        self._options = options
        self._prefill = prefill

    def complete(self, request: ProviderRequest) -> ProviderResponse:
        if request.model not in self._options:
            # An unknown model id never reaches the network: its request options are not known.
            raise ProviderError(BAD_REQUEST)
        system = "\n\n".join(m.content for m in request.messages if m.role == "system")
        turns = [{"role": m.role, "content": m.content} for m in request.messages if m.role != "system"]
        prefill = self._prefill.get(request.model, "")
        if prefill:
            turns.append({"role": "assistant", "content": prefill})
        kwargs: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "messages": turns,
            **self._options[request.model],
        }
        if system:
            kwargs["system"] = system

        started = time.perf_counter()
        try:
            message = self._client.messages.create(**kwargs)
        except anthropic.APIError as exc:
            raise ProviderError(error_kind(exc), (time.perf_counter() - started) * 1000.0) from exc
        latency_ms = (time.perf_counter() - started) * 1000.0

        usage = message.usage
        cache_read = _int(getattr(usage, "cache_read_input_tokens", 0))
        cache_write = _int(getattr(usage, "cache_creation_input_tokens", 0))
        text = "".join(block.text for block in message.content if getattr(block, "type", "") == "text")
        return ProviderResponse(
            # The provider returns only what follows the prefill; the caller gets the whole answer.
            content=prefill + text,
            finish_reason=str(message.stop_reason or "unknown"),
            # The provider reports uncached, cache-read and cache-write input separately; the gateway's total
            # includes all three, with the cache-read part priced lower.
            input_tokens=_int(usage.input_tokens) + cache_read + cache_write,
            cached_input_tokens=cache_read,
            output_tokens=_int(usage.output_tokens),
            latency_ms=latency_ms,
        )
