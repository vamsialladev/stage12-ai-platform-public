"""A mock provider that simulates latency, errors, rate limits and outages. No network, no cost.

Latency is simulated: it is returned on the response and not slept, unless a ``sleep`` function is passed.
Everything random comes from one seeded generator, so a run is repeatable.
"""

from __future__ import annotations

import hashlib
import random
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace

from aiplatform.clock import Clock
from aiplatform.providers.base import (
    BAD_REQUEST,
    RATE_LIMITED,
    SERVER_ERROR,
    TIMEOUT,
    UNAVAILABLE,
    ProviderError,
    ProviderRequest,
    ProviderResponse,
)
from aiplatform.tokens import count_all, count_tokens

ModelFn = Callable[[str], str]
PROMPT_CACHE_TTL_S = 300.0


@dataclass(frozen=True)
class MockModel:
    """One model served by a mock provider. ``fn`` maps the last user message to the answer text."""

    fn: ModelFn
    base_latency_ms: float = 200.0
    jitter_ms: float = 100.0
    error_rate: float = 0.0
    timeout_rate: float = 0.0
    timeout_ms: float = 30000.0


class MockProvider:
    def __init__(
        self,
        name: str,
        models: dict[str, MockModel],
        clock: Clock,
        seed: int = 0,
        rate_limit_per_minute: int | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.name = name
        self._models = dict(models)
        self._clock = clock
        self._rng = random.Random(seed)
        self._rate_limit = rate_limit_per_minute
        self._sleep = sleep
        self._lock = threading.Lock()
        self._outage = False
        self._outage_windows: list[tuple[float, float]] = []
        self._window = -1
        self._window_calls = 0
        self._prefix_seen: dict[str, float] = {}
        self.calls = 0

    # --- controls for tests and scenarios ---------------------------------------------------------------

    def set_outage(self, down: bool) -> None:
        self._outage = down

    def schedule_outage(self, start: float, end: float) -> None:
        self._outage_windows.append((start, end))

    def get_model(self, model_id: str) -> MockModel:
        with self._lock:
            return self._models[model_id]

    def set_model(self, model_id: str, model: MockModel) -> None:
        """Change a model's behaviour at run time (for example, make it slow or flaky during a canary)."""
        with self._lock:
            self._models[model_id] = model

    def degrade(self, model_id: str, error_rate: float | None = None, latency_factor: float = 1.0) -> None:
        current = self.get_model(model_id)
        self.set_model(
            model_id,
            replace(
                current,
                error_rate=current.error_rate if error_rate is None else error_rate,
                base_latency_ms=current.base_latency_ms * latency_factor,
                jitter_ms=current.jitter_ms * latency_factor,
            ),
        )

    def _is_down(self) -> bool:
        now = self._clock.now()
        return self._outage or any(start <= now < end for start, end in self._outage_windows)

    # --- the provider port ------------------------------------------------------------------------------

    def complete(self, request: ProviderRequest) -> ProviderResponse:
        with self._lock:
            self.calls += 1
            if self._is_down():
                raise ProviderError(UNAVAILABLE)
            if self._rate_limit is not None:
                window = int(self._clock.now() // 60)
                if window != self._window:
                    self._window, self._window_calls = window, 0
                self._window_calls += 1
                if self._window_calls > self._rate_limit:
                    raise ProviderError(RATE_LIMITED)
            model = self._models.get(request.model)
            if model is None:
                raise ProviderError(BAD_REQUEST)
            roll = self._rng.random()
            latency_ms = model.base_latency_ms + self._rng.random() * model.jitter_ms
            if roll < model.error_rate:
                raise ProviderError(SERVER_ERROR, latency_ms=latency_ms)
            if roll < model.error_rate + model.timeout_rate:
                raise ProviderError(TIMEOUT, latency_ms=model.timeout_ms)
            cached = self._cached_prefix_tokens(request)
        if self._sleep is not None:
            self._sleep(latency_ms / 1000.0)

        user_text = next((m.content for m in reversed(request.messages) if m.role == "user"), "")
        full = model.fn(user_text)
        words = full.split()
        truncated = len(words) > request.max_tokens
        content = " ".join(words[: request.max_tokens]) if truncated else full
        return ProviderResponse(
            content=content,
            finish_reason="length" if truncated else "stop",
            input_tokens=count_all(m.content for m in request.messages),
            cached_input_tokens=cached,
            output_tokens=count_tokens(content),
            latency_ms=latency_ms,
        )

    def _cached_prefix_tokens(self, request: ProviderRequest) -> int:
        """Simulated prompt caching: the system prompt is the cacheable prefix, scoped by ``cache_scope``."""
        prefix = "\n".join(m.content for m in request.messages if m.role == "system")
        if not prefix:
            return 0
        digest = hashlib.sha256(f"{request.cache_scope}|{request.model}|{prefix}".encode()).hexdigest()
        now = self._clock.now()
        seen_at = self._prefix_seen.get(digest)
        self._prefix_seen[digest] = now
        if seen_at is not None and now - seen_at <= PROMPT_CACHE_TTL_S:
            return count_tokens(prefix)
        return 0
