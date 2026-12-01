# ADR 0007: OpenTelemetry GenAI spans, without prompt or answer text

Status: Accepted (2026-11-28, decided while owner away)

## Context

Incidents need one trace per request showing which tenant, which model, which provider attempts, how many tokens,
and what it cost. Prompts and answers can hold guest data and must not land in a tracing backend.

## Decision

- One span per gateway request (`gateway.request`) and one child span per provider attempt, named
  `chat {model}` as the OpenTelemetry GenAI semantic conventions describe.
- Attempt spans carry `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`,
  `gen_ai.response.model`, `gen_ai.request.max_tokens`, `gen_ai.usage.input_tokens`,
  `gen_ai.usage.output_tokens`, `gen_ai.response.finish_reasons`, and `error.type` on failure.
- Gateway attributes use an `aip.` prefix: `aip.tenant.id`, `aip.team`, `aip.cache.status`, `aip.route.attempts`,
  `aip.route.failover`, `aip.cost.micro_usd`, `aip.prompt.version`.
- **No message content, no API key, no key hash** in any span. A test asserts it.
- All attribute names live in one module, because the GenAI conventions are still marked as in development and
  names have changed between releases (for example `gen_ai.system` became `gen_ai.provider.name`).

## Alternatives considered

| Option | For | Against |
|---|---|---|
| Vendor SDK tracing (LangSmith, Langfuse, Phoenix) | Rich UI | An account and often a cost; vendor attribute names |
| Structured logs only | Simple | No parent and child timing; harder to see failover |
| Capture prompts as span events | Easier debugging | Personal data in the tracing backend; needs redaction and retention rules first |

## Consequences

Tests use the SDK's in-memory exporter. No collector or backend is deployed in the mock phase. Debugging a wrong
answer needs the app's own redacted request log, not the trace.

## What would change this

A stable release of the GenAI conventions (pin to it), or an approved, redacted content-capture policy.
