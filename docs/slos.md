# Gateway SLOs

> DRAFT targets, written 2026-11-28 before any code. No SLO has been measured yet. In the mock phase the measures
> come from tests and a benchmark in GitHub Actions; in production they would come from the traces and metrics
> named below.

## What counts

- A **valid request** is one that passes authentication and validation and is within quota. A 401, 400, 403, 404,
  410 or 429 is the gateway working as designed and is **not** a failure.
- A **failure** is a 5xx from the gateway: 502 (provider error returned), 503 (no provider available) or 500.
- The window is 30 days, rolling.

## SLOs

| SLO | Target | Indicator (how it is measured) | Mock-phase evidence |
|---|---|---|---|
| **Availability** | 99.9% of valid requests answered without a 5xx | `gateway.request` spans: 1 − (spans with status 5xx ÷ spans for valid requests) | Outage scenario test: primary provider down, share of valid requests answered (plan S2) |
| **Added latency, p95** | ≤ 25 ms added by the gateway per request, cache miss, no failover | Duration of `gateway.request` minus the duration of its provider attempt spans | `bench/overhead.py` in Actions: gateway path minus direct call on the same mock provider, 3 runs |
| **Added latency, p99** | ≤ 60 ms | Same | Same benchmark |
| **Cost record completeness** | 100% of provider calls that report usage have a ledger entry with a team | Ledger entries ÷ attempt spans with usage | Cost tests |
| **Rollback time** | A breached canary trigger returns 100% of traffic to the incumbent at the same check | Audit log: time from breach to alias change | Rollback test |

## Error budget

- 99.9% over 30 days allows **0.1%** of valid requests to fail: about **43 minutes** of full outage, or 1 request
  in 1,000.
- **Burn alerts** (multi-window, as in the Google SRE workbook):
  - Page: 14.4× burn over 1 hour and 5 minutes (2% of the budget in an hour).
  - Ticket: 6× burn over 6 hours and 30 minutes (5% of the budget in six hours).
- **Policy when the budget is spent:** freeze model promotions and config changes that are not fixes; canary steps
  do not advance; the next work item is the top cause from the incident review.
- A model rollout that triggers an automatic rollback spends budget only for the canary share that saw failures.

## What the SLOs do not cover

- The provider's own latency and quality. Those are tracked per model (p50, p95, error rate) and judged by the
  model-change gate, not by the gateway SLO.
- Requests refused by quota. Those are counted and reported to the app team, not treated as downtime.

## Measurement gaps (honest list)

- Mock providers have simulated latency; added latency is measured on a GitHub Actions runner, which is noisy and
  is not production hardware. The benchmark reports the spread across runs.
- One process, in-memory state. Availability under a gateway restart or with two replicas is not measured (Roadmap).
