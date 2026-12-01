"""Cost attribution: an append-only ledger in whole micro-dollars (ADR 0006).

Cost comes from provider-reported usage and the registry's prices. The team always comes from the tenant
record. Prices are micro-dollars per million tokens, so cost = tokens x price / 1,000,000, rounded up.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from aiplatform.registry import ModelSpec

MILLION = 1_000_000
PLATFORM_TEAM = "platform"


def cost_micro_usd(spec: ModelSpec, input_tokens: int, cached_input_tokens: int, output_tokens: int) -> int:
    if min(input_tokens, cached_input_tokens, output_tokens) < 0 or cached_input_tokens > input_tokens:
        raise ValueError("token counts must be non-negative and cached tokens cannot exceed input tokens")
    input_price, cached_price, output_price = spec.prices_for(input_tokens)
    numerator = (
        (input_tokens - cached_input_tokens) * input_price
        + cached_input_tokens * cached_price
        + output_tokens * output_price
    )
    return -(-numerator // MILLION)


def worst_case_micro_usd(route: list[ModelSpec], input_tokens: int, max_tokens: int) -> int:
    """The most a call could cost on any target of a route, with no cache discount."""
    return max(cost_micro_usd(spec, input_tokens, 0, max_tokens) for spec in route)


@dataclass(frozen=True)
class LedgerEntry:
    request_id: str
    tenant: str
    team: str
    provider: str
    model: str
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    micro_usd: int
    kind: str = "request"  # request | cache_hit | shadow | probe | eval


@dataclass
class ModelCost:
    model: str
    requests: int = 0
    cost_micro_usd: int = 0


@dataclass
class TeamCost:
    team: str
    requests: int = 0
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    cost_micro_usd: int = 0
    by_model: dict[str, ModelCost] = field(default_factory=dict)


class CostLedger:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: list[LedgerEntry] = []

    def record(self, entry: LedgerEntry) -> None:
        if not entry.team:
            raise ValueError("a ledger entry needs a team")
        with self._lock:
            self._entries.append(entry)

    def entries(self) -> tuple[LedgerEntry, ...]:
        with self._lock:
            return tuple(self._entries)

    def total_micro_usd(self) -> int:
        return sum(entry.micro_usd for entry in self.entries())

    def by_team(self) -> list[TeamCost]:
        teams: dict[str, TeamCost] = {}
        for entry in self.entries():
            team = teams.setdefault(entry.team, TeamCost(team=entry.team))
            team.requests += 1
            team.input_tokens += entry.input_tokens
            team.cached_input_tokens += entry.cached_input_tokens
            team.output_tokens += entry.output_tokens
            team.cost_micro_usd += entry.micro_usd
            model = team.by_model.setdefault(entry.model, ModelCost(model=entry.model))
            model.requests += 1
            model.cost_micro_usd += entry.micro_usd
        return [teams[name] for name in sorted(teams)]
