# ADR 0003: Three quotas, reserve-then-settle, fail closed without a budget

Status: Accepted (2026-11-28, decided while owner away)

## Context

One app's loop must not spend another team's budget, and no request may reach a provider unless a spend cap is in
force. The cost of a request is only known after the provider answers.

## Decision

Per tenant, checked in this order before any provider call:

1. **Requests per minute** (fixed one-minute window).
2. **Tokens per day** (input plus output, UTC day).
3. **Monthly budget in micro-dollars** (UTC month).

Spend uses **reserve-then-settle**: before the call the gateway reserves the worst case (estimated input tokens plus
`max_tokens`, at the most expensive target on the route). If the reservation does not fit, the request is refused
with 429 and no provider is called. After the call the reservation is replaced by the provider-reported cost.

**Fail closed:** a tenant with no budget, or a budget of zero, is refused. `max_tokens` is required on every request.
In live mode the process refuses to start without `AIP_SPEND_CAP_USD`, a platform-wide cap checked the same way.

## Alternatives considered

| Option | For | Against |
|---|---|---|
| Check the budget after the call | Simple, exact | The request that breaks the budget has already been paid for; concurrent requests overshoot together |
| Token bucket instead of a fixed window | Smoother | Harder to explain to an app team; the difference does not matter at this scale |
| Soft limits with alerts only | Never blocks an app | Does not stop a runaway loop; fails the "no spend without a cap" rule |
| Default budget when none is set | Fewer onboarding errors | A silent default is spend nobody approved |

## Consequences

Reservations are pessimistic, so a tenant near its budget is refused slightly early. Cache hits reserve nothing and
cost nothing. State is in memory; a second replica would need a shared store (Roadmap).

## What would change this

More than one gateway replica (move counters to Redis or Postgres with atomic updates), or providers that expose a
hard per-key budget that can be trusted instead.
