"""Routing and provider failover (ADR 0004).

Targets are tried in order, one attempt each. The router moves on only for retryable errors and skips a
target whose breaker is open. A non-retryable error is returned at once. Each attempt gets one
OpenTelemetry GenAI span (ADR 0007) with no message content.

Breakers are kept per provider and model: one failing model (for example a canary) must not take the
provider's other models out of rotation.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from opentelemetry.trace import Status, StatusCode, Tracer

from aiplatform import telemetry as t
from aiplatform.breaker import CircuitBreaker
from aiplatform.errors import GatewayError, provider_failed, unavailable
from aiplatform.providers.base import Provider, ProviderError, ProviderRequest, ProviderResponse
from aiplatform.registry import ModelSpec

SKIPPED_OPEN = "breaker_open"


def breaker_key(spec: ModelSpec) -> str:
    return f"{spec.provider}/{spec.id}"


@dataclass(frozen=True)
class Attempt:
    provider: str
    model: str
    error: str | None
    latency_ms: float


@dataclass(frozen=True)
class RouteResult:
    spec: ModelSpec
    response: ProviderResponse
    attempts: tuple[Attempt, ...]

    @property
    def calls_made(self) -> int:
        return sum(1 for attempt in self.attempts if attempt.error != SKIPPED_OPEN)

    @property
    def failover(self) -> bool:
        return self.spec.id != self.attempts[0].model


class RouteFailed(Exception):
    """Every target failed or was skipped. Carries the attempts and the error to return to the caller."""

    def __init__(self, error: GatewayError, attempts: tuple[Attempt, ...]) -> None:
        super().__init__(str(error))
        self.error = error
        self.attempts = attempts


class Router:
    def __init__(self, providers: Mapping[str, Provider], breaker: CircuitBreaker, tracer: Tracer) -> None:
        self._providers = dict(providers)
        self._breaker = breaker
        self._tracer = tracer

    def _attempt(self, provider: Provider, spec: ModelSpec, request: ProviderRequest) -> ProviderResponse:
        with self._tracer.start_as_current_span(
            t.attempt_span_name(spec.id), record_exception=False, set_status_on_exception=False
        ) as span:
            span.set_attribute(t.GEN_AI_OPERATION_NAME, t.OPERATION_CHAT)
            span.set_attribute(t.GEN_AI_PROVIDER_NAME, spec.provider)
            span.set_attribute(t.GEN_AI_REQUEST_MODEL, spec.id)
            span.set_attribute(t.GEN_AI_REQUEST_MAX_TOKENS, request.max_tokens)
            try:
                response = provider.complete(request)
            except ProviderError as exc:
                span.set_attribute(t.ERROR_TYPE, exc.kind)
                span.set_status(Status(StatusCode.ERROR, exc.kind))
                raise
            span.set_attribute(t.GEN_AI_RESPONSE_MODEL, spec.id)
            span.set_attribute(t.GEN_AI_RESPONSE_FINISH_REASONS, [response.finish_reason])
            span.set_attribute(t.GEN_AI_USAGE_INPUT_TOKENS, response.input_tokens)
            span.set_attribute(t.GEN_AI_USAGE_OUTPUT_TOKENS, response.output_tokens)
            span.set_attribute(t.AIP_CACHED_INPUT_TOKENS, response.cached_input_tokens)
            span.set_attribute(t.AIP_PROVIDER_LATENCY_MS, response.latency_ms)
            return response

    def call(self, route: list[ModelSpec], build: Callable[[ModelSpec], ProviderRequest]) -> RouteResult:
        attempts: list[Attempt] = []
        for spec in route:
            key = breaker_key(spec)
            provider = self._providers.get(spec.provider)
            if provider is None or not self._breaker.allow(key):
                attempts.append(Attempt(spec.provider, spec.id, SKIPPED_OPEN, 0.0))
                continue
            try:
                response = self._attempt(provider, spec, build(spec))
            except ProviderError as exc:
                attempts.append(Attempt(spec.provider, spec.id, exc.kind, exc.latency_ms))
                if not exc.retryable:
                    # The request itself is the problem. The provider is healthy, so the breaker is not opened,
                    # and the provider's own message is not passed on (it may quote the prompt).
                    self._breaker.record_success(key)
                    error = provider_failed("The provider rejected the request.")
                    raise RouteFailed(error, tuple(attempts)) from None
                self._breaker.record_failure(key)
                continue
            self._breaker.record_success(key)
            attempts.append(Attempt(spec.provider, spec.id, None, response.latency_ms))
            return RouteResult(spec=spec, response=response, attempts=tuple(attempts))
        retry_after = min((self._breaker.seconds_until_trial(breaker_key(spec)) for spec in route), default=1)
        raise RouteFailed(unavailable("No provider is available for this model.", retry_after), tuple(attempts))
