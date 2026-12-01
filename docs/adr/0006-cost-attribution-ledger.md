# ADR 0006: An append-only cost ledger in whole micro-dollars

Status: Accepted (2026-11-28, decided while owner away)

## Context

Finance needs cost per team. Today nobody can produce it. Cost must add up exactly, and an app must not be able to
bill another team.

## Decision

- One ledger entry per provider call that reported usage: request id, tenant, team, provider, model, input tokens,
  cached input tokens, output tokens, cost. Shadow traffic is recorded against the `platform` team, not the tenant.
- Cost is computed from **provider-reported usage** and the registry's prices, in **whole micro-dollars**
  (1 USD = 1,000,000). Prices are per million tokens, so cost = tokens × price-per-million (micro-dollars per
  million tokens gives micro-dollars after dividing by 1,000,000; the division rounds up, so the ledger never
  under-counts).
- The team is read from the tenant record (ADR 0002). There is no request field for it.
- The ledger is append-only. Reports are sums over it. A cache hit writes an entry with zero cost.

## Alternatives considered

| Option | For | Against |
|---|---|---|
| Floating-point dollars | Familiar | Sums drift; "adds up to the cent" cannot be asserted |
| Estimate tokens in the gateway | Works without provider usage | Disagrees with the invoice; provider usage is the source of truth |
| Team as a request header | Flexible | Lets an app bill another team |
| Only export metrics, no ledger | Less code | No per-request evidence when a cost spike is investigated |

## Consequences

Rounding up adds at most one micro-dollar per call. The in-memory ledger is lost on restart in the mock phase; a
real deployment writes it to a database (Roadmap). Prices are data in the registry and must be updated when a
provider changes them.

## What would change this

A provider invoice that disagrees with the ledger in M7. Then the price table or the usage mapping is wrong and gets
fixed before anything else.
