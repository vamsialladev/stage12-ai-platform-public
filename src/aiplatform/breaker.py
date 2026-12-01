"""A circuit breaker per provider (ADR 0004).

Closed: calls pass. After ``threshold`` consecutive failures it opens and the provider is skipped for
``cooldown_s``. Then one trial call is let through (half-open): a success closes it, a failure opens it again.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from aiplatform.clock import Clock

CLOSED = "closed"
OPEN = "open"
HALF_OPEN = "half_open"


@dataclass
class _Breaker:
    failures: int = 0
    opened_at: float | None = None
    trial_in_flight: bool = False


class CircuitBreaker:
    def __init__(self, clock: Clock, threshold: int = 3, cooldown_s: float = 30.0) -> None:
        self._clock = clock
        self._threshold = threshold
        self._cooldown_s = cooldown_s
        self._lock = threading.Lock()
        self._breakers: dict[str, _Breaker] = {}

    def state(self, provider: str) -> str:
        with self._lock:
            breaker = self._breakers.get(provider)
            if breaker is None or breaker.opened_at is None:
                return CLOSED
            if self._clock.now() - breaker.opened_at >= self._cooldown_s:
                return HALF_OPEN
            return OPEN

    def allow(self, provider: str) -> bool:
        """May a call go to this provider now? In half-open state only one trial call is allowed at a time."""
        with self._lock:
            breaker = self._breakers.setdefault(provider, _Breaker())
            if breaker.opened_at is None:
                return True
            if self._clock.now() - breaker.opened_at < self._cooldown_s:
                return False
            if breaker.trial_in_flight:
                return False
            breaker.trial_in_flight = True
            return True

    def record_success(self, provider: str) -> None:
        with self._lock:
            self._breakers[provider] = _Breaker()

    def record_failure(self, provider: str) -> None:
        with self._lock:
            breaker = self._breakers.setdefault(provider, _Breaker())
            breaker.failures += 1
            if breaker.trial_in_flight or breaker.failures >= self._threshold:
                breaker.opened_at = self._clock.now()
                breaker.trial_in_flight = False

    def seconds_until_trial(self, provider: str) -> int:
        with self._lock:
            breaker = self._breakers.get(provider)
            if breaker is None or breaker.opened_at is None:
                return 0
            return max(0, int(self._cooldown_s - (self._clock.now() - breaker.opened_at)) + 1)
