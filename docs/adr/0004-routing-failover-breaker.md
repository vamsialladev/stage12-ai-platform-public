# ADR 0004: Ordered targets, retry only retryable errors, a circuit breaker per provider

Status: Accepted (2026-11-28, decided while owner away)

## Context

Providers fail in different ways: rate limits, timeouts, server errors, full outages. Some failures are the
caller's fault and must not be retried elsewhere. A failing provider should stop receiving traffic quickly.

## Decision

- Each model in the registry lists an **ordered route**: the primary target, then fallbacks of the same capability
  class. A fallback is another provider serving an equivalent model, never a silently weaker one.
- The router tries targets in order. It moves on only for **retryable** errors: rate limited, timeout, server error,
  unavailable. Bad request, auth and content errors are returned at once.
- One **circuit breaker per provider and model**: it opens after 3 consecutive failures, skips that target for
  30 seconds, then lets one trial request through (half-open). A success closes it. (Changed during the build,
  2026-11-28: the first design had one breaker per provider. A failing canary model would then have taken the
  provider's healthy models out of rotation, so the key became provider plus model.)
- At most one attempt per target per request. The response says how many attempts were made and whether failover
  happened. If every target fails or is open, the gateway answers 503 with `Retry-After`.
- A failed attempt is not billed to the tenant when the provider reports no usage.

## Alternatives considered

| Option | For | Against |
|---|---|---|
| Retry the same provider with backoff | Handles blips | Adds latency inside the request; hides an outage; the SDKs already do it |
| Weighted or latency-based load balancing | Better use of capacity | Makes cost and cache behaviour harder to predict; not needed for two providers |
| Fail over to any available model | Highest availability | A weaker model answering silently is a quality incident; quality changes go through the model-change pipeline |
| No breaker, just per-request failover | Less state | Every request pays the failed attempt during an outage |

## Consequences

During an outage the first three requests pay one failed attempt each; later ones skip the provider. Prompt-cache
savings are lost on the fallback provider. Streaming failover is not covered (streaming is out of scope).

## What would change this

Real traffic data showing blips are common (add one short same-provider retry), or more than two providers per model.
