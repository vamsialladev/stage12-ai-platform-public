"""OpenTelemetry GenAI traces (ADR 0007).

All attribute names live here, because the GenAI semantic conventions are still marked as in development.
Spans never carry message content, API keys or key hashes.
"""

from __future__ import annotations

from opentelemetry import trace
from opentelemetry.trace import Tracer, TracerProvider

# OpenTelemetry GenAI semantic conventions (development status when written, 2026-11).
GEN_AI_OPERATION_NAME = "gen_ai.operation.name"
GEN_AI_PROVIDER_NAME = "gen_ai.provider.name"
GEN_AI_REQUEST_MODEL = "gen_ai.request.model"
GEN_AI_REQUEST_MAX_TOKENS = "gen_ai.request.max_tokens"
GEN_AI_RESPONSE_MODEL = "gen_ai.response.model"
GEN_AI_RESPONSE_FINISH_REASONS = "gen_ai.response.finish_reasons"
GEN_AI_USAGE_INPUT_TOKENS = "gen_ai.usage.input_tokens"
GEN_AI_USAGE_OUTPUT_TOKENS = "gen_ai.usage.output_tokens"
ERROR_TYPE = "error.type"

# The gateway's own attributes.
AIP_REQUEST_ID = "aip.request.id"
AIP_TENANT_ID = "aip.tenant.id"
AIP_TEAM = "aip.team"
AIP_REQUESTED_MODEL = "aip.requested_model"
AIP_PROMPT_VERSION = "aip.prompt.version"
AIP_CACHE_STATUS = "aip.cache.status"
AIP_ROUTE_ATTEMPTS = "aip.route.attempts"
AIP_ROUTE_FAILOVER = "aip.route.failover"
AIP_COST_MICRO_USD = "aip.cost.micro_usd"
AIP_CACHED_INPUT_TOKENS = "aip.usage.cached_input_tokens"
AIP_PROVIDER_LATENCY_MS = "aip.provider.latency_ms"
AIP_CANARY = "aip.rollout.canary"
AIP_HTTP_STATUS = "aip.http.status"
# Guardrail outcome names only (ADR 0013). Never the answer, the message or the text for the guest.
AIP_GUARDRAIL_OUTCOME = "aip.guardrail.outcome"
AIP_GUARDRAIL_REASON = "aip.guardrail.reason"
AIP_GUARDRAIL_HANDOFF = "aip.guardrail.human_handoff"

OPERATION_CHAT = "chat"
GATEWAY_SPAN = "gateway.request"
TRACER_NAME = "aiplatform.gateway"


def get_tracer(provider: TracerProvider | None = None) -> Tracer:
    """A tracer from the given provider, or from the global one (a no-op unless the host configures it)."""
    if provider is not None:
        return provider.get_tracer(TRACER_NAME)
    return trace.get_tracer(TRACER_NAME)


def attempt_span_name(model: str) -> str:
    return f"{OPERATION_CHAT} {model}"
