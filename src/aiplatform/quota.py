"""Per-tenant quotas with reserve-then-settle spend control (ADR 0003).

Three limits, checked before any provider call: requests per minute, tokens per day, and a monthly budget in
micro-dollars. A tenant with no budget is refused: there is no spend without a cap.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from aiplatform.clock import Clock, utc_datetime
from aiplatform.errors import forbidden, too_many
from aiplatform.tenants import Tenant


@dataclass(frozen=True)
class Reservation:
    tenant_id: str
    tokens: int
    micro_usd: int
    day: str
    month: str


@dataclass(frozen=True)
class UsageSnapshot:
    requests_this_minute: int
    tokens_today: int
    spend_month_micro_usd: int
    budget_month_micro_usd: int
    remaining_month_micro_usd: int


@dataclass
class _State:
    minute: int = -1
    minute_requests: int = 0
    day: str = ""
    day_tokens: int = 0
    day_reserved_tokens: int = 0
    month: str = ""
    month_spend: int = 0
    month_reserved: int = 0


class QuotaManager:
    def __init__(self, clock: Clock, platform_cap_micro_usd: int | None = None) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._states: dict[str, _State] = {}
        # Optional cap across all tenants and the platform's own traffic (required in live mode).
        self._platform_cap = platform_cap_micro_usd
        self._platform_spend = 0
        self._platform_reserved = 0

    def _roll(self, tenant_id: str, now: datetime) -> _State:
        state = self._states.setdefault(tenant_id, _State())
        minute = int(now.timestamp() // 60)
        if state.minute != minute:
            state.minute, state.minute_requests = minute, 0
        day = now.strftime("%Y-%m-%d")
        if state.day != day:
            state.day, state.day_tokens, state.day_reserved_tokens = day, 0, 0
        month = now.strftime("%Y-%m")
        if state.month != month:
            state.month, state.month_spend, state.month_reserved = month, 0, 0
        return state

    def admit(self, tenant: Tenant) -> None:
        """Count one request against the per-minute limit, or refuse it with 429."""
        now = utc_datetime(self._clock)
        with self._lock:
            state = self._roll(tenant.id, now)
            if state.minute_requests >= tenant.requests_per_minute:
                raise too_many("rate_limited", "Requests per minute limit reached.", 60 - now.second)
            state.minute_requests += 1

    def reserve(self, tenant: Tenant, tokens: int, micro_usd: int) -> Reservation:
        """Hold the worst-case tokens and cost of one call, or refuse before any provider is called."""
        if tenant.budget_month_micro_usd is None or tenant.budget_month_micro_usd <= 0:
            raise forbidden("no_spend_cap", "This tenant has no budget configured, so no spend is allowed.")
        now = utc_datetime(self._clock)
        with self._lock:
            state = self._roll(tenant.id, now)
            if state.day_tokens + state.day_reserved_tokens + tokens > tenant.tokens_per_day:
                raise too_many("quota_exceeded", "Tokens per day quota reached.", _seconds_to_midnight(now))
            if state.month_spend + state.month_reserved + micro_usd > tenant.budget_month_micro_usd:
                raise too_many("budget_exceeded", "Monthly budget reached.", _seconds_to_month_end(now))
            if (
                self._platform_cap is not None
                and self._platform_spend + self._platform_reserved + micro_usd > self._platform_cap
            ):
                raise too_many("budget_exceeded", "Platform spend cap reached.", _seconds_to_month_end(now))
            state.day_reserved_tokens += tokens
            state.month_reserved += micro_usd
            self._platform_reserved += micro_usd
            return Reservation(tenant.id, tokens, micro_usd, state.day, state.month)

    def _unreserve(self, state: _State, reservation: Reservation) -> None:
        if state.day == reservation.day:
            state.day_reserved_tokens = max(0, state.day_reserved_tokens - reservation.tokens)
        if state.month == reservation.month:
            state.month_reserved = max(0, state.month_reserved - reservation.micro_usd)
        self._platform_reserved = max(0, self._platform_reserved - reservation.micro_usd)

    def settle(self, reservation: Reservation, tokens: int, micro_usd: int) -> None:
        """Replace a reservation with what the provider reported."""
        now = utc_datetime(self._clock)
        with self._lock:
            state = self._roll(reservation.tenant_id, now)
            self._unreserve(state, reservation)
            state.day_tokens += tokens
            state.month_spend += micro_usd
            self._platform_spend += micro_usd

    def release(self, reservation: Reservation) -> None:
        """Drop a reservation when no provider reported usage (every attempt failed)."""
        now = utc_datetime(self._clock)
        with self._lock:
            self._unreserve(self._roll(reservation.tenant_id, now), reservation)

    def platform_can_spend(self, micro_usd: int) -> bool:
        """May the platform's own traffic (shadow, probes, evals) spend this much without passing the cap?"""
        with self._lock:
            if self._platform_cap is None:
                return True
            return self._platform_spend + self._platform_reserved + micro_usd <= self._platform_cap

    def charge_platform(self, micro_usd: int) -> None:
        """Count the platform's own traffic against the platform cap. Check ``platform_can_spend`` first."""
        with self._lock:
            self._platform_spend += micro_usd

    def platform_spend_micro_usd(self) -> int:
        with self._lock:
            return self._platform_spend

    def snapshot(self, tenant: Tenant) -> UsageSnapshot:
        now = utc_datetime(self._clock)
        with self._lock:
            state = self._roll(tenant.id, now)
            budget = tenant.budget_month_micro_usd or 0
            return UsageSnapshot(
                requests_this_minute=state.minute_requests,
                tokens_today=state.day_tokens,
                spend_month_micro_usd=state.month_spend,
                budget_month_micro_usd=budget,
                remaining_month_micro_usd=max(0, budget - state.month_spend - state.month_reserved),
            )


def _seconds_to_midnight(now: datetime) -> int:
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((tomorrow - now).total_seconds())


def _seconds_to_month_end(now: datetime) -> int:
    first_next = datetime(now.year + (now.month == 12), now.month % 12 + 1, 1, tzinfo=UTC)
    return int((first_next - now).total_seconds())


def require_cap_for_live(mode: str, cap_usd: str | None) -> int | None:
    """Start-up check: live mode refuses to start without a positive spend cap. Returns the cap in micro-dollars."""
    if mode not in ("mock", "live"):
        raise ValueError(f"AIP_PROVIDER_MODE must be 'mock' or 'live', not {mode!r}")
    if cap_usd is None or cap_usd.strip() == "":
        if mode == "live":
            raise ValueError("live mode needs AIP_SPEND_CAP_USD: no spend without a cap")
        return None
    cap = round(float(cap_usd) * 1_000_000)
    if cap <= 0:
        raise ValueError("AIP_SPEND_CAP_USD must be greater than zero")
    return cap
