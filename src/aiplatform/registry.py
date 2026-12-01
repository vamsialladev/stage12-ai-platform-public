"""Model registry with deprecation and retirement dates, routes and aliases (ADR 0009).

Apps call an alias. An alias points at one incumbent model and, during a model change, may also carry a shadow
model (sees copies, never answers) or a canary model with a traffic share (ADR 0008).
"""

from __future__ import annotations

import hashlib
import threading
import tomllib
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from aiplatform.errors import not_found

ACTIVE = "active"
DEPRECATED = "deprecated"
RETIRED = "retired"
STATUSES = (ACTIVE, DEPRECATED, RETIRED)


@dataclass(frozen=True)
class ModelSpec:
    id: str
    provider: str
    version: str
    # Prices are whole micro-dollars per million tokens (1_000_000 = $1.00 per million tokens).
    input_price: int
    cached_input_price: int
    output_price: int
    status: str = ACTIVE
    deprecation_date: date | None = None
    retirement_date: date | None = None
    fallbacks: tuple[str, ...] = ()
    # Some providers charge a higher price for a whole request once its input passes a size. None = one price.
    long_context_threshold: int | None = None
    long_input_price: int | None = None
    long_cached_input_price: int | None = None
    long_output_price: int | None = None
    # A provider note such as "retirement not sooner than this date". It is a floor, not a date: the model keeps
    # being routed after it, and the deprecation report lists it as "watch".
    retirement_not_before: date | None = None

    def prices_for(self, input_tokens: int) -> tuple[int, int, int]:
        """(input, cached input, output) prices for a request with this many input tokens."""
        if self.long_context_threshold is not None and input_tokens > self.long_context_threshold:
            return (
                self.long_input_price if self.long_input_price is not None else self.input_price,
                self.long_cached_input_price if self.long_cached_input_price is not None else self.cached_input_price,
                self.long_output_price if self.long_output_price is not None else self.output_price,
            )
        return (self.input_price, self.cached_input_price, self.output_price)

    def status_on(self, today: date) -> str:
        """The status that applies on a date: a passed date overrides the stored status."""
        if self.status == RETIRED or (self.retirement_date is not None and today >= self.retirement_date):
            return RETIRED
        if self.status == DEPRECATED or (self.deprecation_date is not None and today >= self.deprecation_date):
            return DEPRECATED
        return ACTIVE


@dataclass(frozen=True)
class AliasState:
    incumbent: str
    shadow: str | None = None
    canary: str | None = None
    canary_share: float = 0.0


@dataclass(frozen=True)
class Choice:
    """Which model answers one request, and which model (if any) gets a shadow copy."""

    requested: str
    alias: str | None
    serve: ModelSpec
    is_canary: bool
    shadow: ModelSpec | None


def traffic_fraction(alias: str, request_id: str) -> float:
    """A stable number in [0, 1) for one request on one alias. The same request always lands on the same side."""
    digest = hashlib.sha256(f"{alias}:{request_id}".encode()).hexdigest()
    return int(digest[:12], 16) / float(16**12)


class ModelRegistry:
    def __init__(self, models: list[ModelSpec], aliases: dict[str, str]) -> None:
        self._lock = threading.Lock()
        self._models: dict[str, ModelSpec] = {}
        for spec in models:
            if spec.status not in STATUSES:
                raise ValueError(f"unknown status for {spec.id}: {spec.status}")
            if spec.id in self._models:
                raise ValueError(f"duplicate model id: {spec.id}")
            self._models[spec.id] = spec
        for spec in models:
            for fallback in spec.fallbacks:
                if fallback not in self._models:
                    raise ValueError(f"{spec.id} lists an unknown fallback: {fallback}")
        self._aliases: dict[str, AliasState] = {}
        for alias, target in aliases.items():
            if alias in self._models:
                raise ValueError(f"alias collides with a model id: {alias}")
            if target not in self._models:
                raise ValueError(f"alias {alias} points at an unknown model: {target}")
            self._aliases[alias] = AliasState(incumbent=target)

    # --- lookups -------------------------------------------------------------------------------------------

    def model(self, model_id: str) -> ModelSpec:
        try:
            return self._models[model_id]
        except KeyError:
            raise not_found("Unknown model or alias.") from None

    def models(self) -> tuple[ModelSpec, ...]:
        return tuple(self._models.values())

    def alias(self, alias: str) -> AliasState:
        with self._lock:
            return self._aliases[alias]

    def aliases(self) -> dict[str, AliasState]:
        with self._lock:
            return dict(self._aliases)

    def aliases_for(self, model_id: str) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(name for name, state in self._aliases.items() if state.incumbent == model_id))

    def choose(self, name: str, request_id: str) -> Choice:
        """Resolve a requested name (alias or model id) to the model that serves this request."""
        with self._lock:
            state = self._aliases.get(name)
        if state is None:
            return Choice(requested=name, alias=None, serve=self.model(name), is_canary=False, shadow=None)
        if state.canary is not None and traffic_fraction(name, request_id) < state.canary_share:
            return Choice(requested=name, alias=name, serve=self.model(state.canary), is_canary=True, shadow=None)
        shadow = self.model(state.shadow) if state.shadow is not None else None
        return Choice(requested=name, alias=name, serve=self.model(state.incumbent), is_canary=False, shadow=shadow)

    def route(self, spec: ModelSpec, today: date) -> list[ModelSpec]:
        """The ordered targets for a model: itself, then its fallbacks. Retired models are never routed to."""
        targets = [spec, *(self.model(model_id) for model_id in spec.fallbacks)]
        return [target for target in targets if target.status_on(today) != RETIRED]

    def retiring_within(self, today: date, days: int) -> list[tuple[ModelSpec, tuple[str, ...]]]:
        """Models that retire within ``days`` and are not retired yet, with the aliases that point at them."""
        horizon = today + timedelta(days=days)
        out: list[tuple[ModelSpec, tuple[str, ...]]] = []
        for spec in self._models.values():
            if spec.retirement_date is None or spec.status_on(today) == RETIRED:
                continue
            if spec.retirement_date <= horizon:
                out.append((spec, self.aliases_for(spec.id)))
        return sorted(out, key=lambda item: (item[0].retirement_date or today, item[0].id))

    # --- changes made by the model-change pipeline only -----------------------------------------------------

    def _set(self, alias: str, state: AliasState) -> None:
        for model_id in (state.incumbent, state.shadow, state.canary):
            if model_id is not None:
                self.model(model_id)
        if not 0.0 <= state.canary_share <= 1.0:
            raise ValueError("canary share must be between 0 and 1")
        with self._lock:
            if alias not in self._aliases:
                raise KeyError(alias)
            self._aliases[alias] = state

    def set_shadow(self, alias: str, candidate: str | None) -> None:
        self._set(alias, AliasState(incumbent=self.alias(alias).incumbent, shadow=candidate))

    def set_canary(self, alias: str, candidate: str, share: float) -> None:
        self._set(alias, AliasState(incumbent=self.alias(alias).incumbent, canary=candidate, canary_share=share))

    def promote(self, alias: str, candidate: str) -> None:
        self._set(alias, AliasState(incumbent=candidate))

    def restore_incumbent(self, alias: str) -> None:
        """Rollback: 100% of traffic back to the incumbent, no shadow, no canary."""
        self._set(alias, AliasState(incumbent=self.alias(alias).incumbent))


def _parse_date(value: object) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _optional_int(value: object) -> int | None:
    return None if value is None else int(str(value))


def load_registry(path: Path) -> ModelRegistry:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    models = [
        ModelSpec(
            id=model_id,
            provider=str(item["provider"]),
            version=str(item["version"]),
            input_price=int(item["input_price"]),
            cached_input_price=int(item["cached_input_price"]),
            output_price=int(item["output_price"]),
            status=str(item.get("status", ACTIVE)),
            deprecation_date=_parse_date(item.get("deprecation_date")),
            retirement_date=_parse_date(item.get("retirement_date")),
            fallbacks=tuple(str(name) for name in item.get("fallbacks", ())),
            long_context_threshold=_optional_int(item.get("long_context_threshold")),
            long_input_price=_optional_int(item.get("long_input_price")),
            long_cached_input_price=_optional_int(item.get("long_cached_input_price")),
            long_output_price=_optional_int(item.get("long_output_price")),
            retirement_not_before=_parse_date(item.get("retirement_not_before")),
        )
        for model_id, item in raw.get("models", {}).items()
    ]
    aliases = {str(name): str(target) for name, target in raw.get("aliases", {}).items()}
    return ModelRegistry(models, aliases)
