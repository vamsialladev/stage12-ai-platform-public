# ADR 0001: Build a thin gateway in Python, for this stage

Status: Accepted (2026-11-28, decided while owner away)

## Context

Four AI apps call providers directly. The platform needs one entry point for auth, quotas, routing, caching, cost
records and model rollouts. The earlier stages are Python and FastAPI. This stage must show how each control works
and prove each one with a test.

## Decision

Write a small gateway in Python 3.12 with FastAPI. The logic lives in plain modules (`quota`, `router`, `cache`,
`cost`, `registry`, `pipeline`) with injected clocks and providers, so every rule is unit-testable. FastAPI is only
the HTTP shell.

## Alternatives considered

| Option | For | Against |
|---|---|---|
| LiteLLM proxy | Many providers, budgets and fallbacks already built | The controls would be configuration, not something this stage can show and test line by line; a large dependency to audit |
| Envoy AI Gateway or Kong AI Gateway | Production-grade data plane, real rate limiting | Needs a cluster; cannot run as plain tests; the model-change pipeline would still be custom |
| A managed gateway (Portkey, Cloudflare AI Gateway, Bedrock) | No operations work | Costs money or an account (a hard stop here); vendor-specific |
| Each app keeps its own client library | No new service | Leaves all five problems in the plan unsolved |

## Consequences

- The mechanisms are visible and tested. The data plane is not hardened for high load: in-memory state, one process.
- At a real company the likely answer is to adopt a proven gateway and keep only the policy and the model-change
  pipeline as custom code. The README says so.

## What would change this

A real deployment with more than one replica, or a need for more than a handful of providers. Then adopt a proven
data plane and move these rules behind it.
