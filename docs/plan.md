# Stage 12 plan: AI Platform (shared model gateway and safe model changes)

> Simulated engagement for a fictional hotel group (Beach Resort, Mountain Lodge). Synthetic data. Written
> 2026-11-28, before any code. Targets below are **DRAFT** until the owner confirms them.

## 1. Problem

The hotel group now runs several AI apps (the knowledge assistant, the guest request agent, the loyalty support
tool, the draft-serving work). Each one calls a model provider on its own. That has five costs:

1. **Keys everywhere.** Every app holds a provider key. A leak in one app exposes the account.
2. **No shared limits.** One app's loop can spend the whole budget, and nobody can say which team spent what.
3. **No failover.** A provider outage takes each app down separately, and each app has its own retry code.
4. **Model changes are risky.** A provider retires a model, or a new one looks better. Each team swaps by hand, with
   no shared eval gate and no rollback.
5. **Uneven evidence.** Traces, cost records and cache rules differ per app, so incidents take longer to explain.

## 2. Users

| User | What they need |
|---|---|
| **Platform team** (owns the gateway) | One place for keys, quotas, routing, cost records and model rollouts; alerts when an SLO burns |
| **App teams** (knowledge assistant, guest request agent, loyalty support) | One stable API, a clear quota, their own cost report, and model upgrades that can't silently break them |
| **Finance and operations** (read-only) | Cost per team per month from provider-reported usage |
| **Security and compliance** (review) | Tenant isolation, key handling, an audit trail for every model change |

## 3. Baseline (measured before the gateway is judged)

The baseline is **apps calling providers directly**. In the mock phase it is measured the same way the gateway is:

| Baseline measure | How | Why it matters |
|---|---|---|
| Direct call latency | The same mock provider, called without the gateway, same seed and request set | Gateway **added** latency = gateway path minus this |
| Direct call availability during a provider outage | Same outage schedule, no failover | What failover has to beat |
| Direct call cost visibility | No ledger: cost per team is unknown by construction | What attribution adds |
| Model swap safety | A config change with no gate (the bad model serves 100% at once) | What the pipeline has to beat |

Numbers go into the README only after a GitHub Actions run produces them (`docs/verification-log.md`).

## 4. Success metrics (DRAFT targets)

| # | Metric | Target | Measured by |
|---|---|---|---|
| S1 | Gateway added latency, p95 (in process, mock provider with fixed latency) | ≤ 25 ms | `bench/overhead.py` in Actions, 3 runs |
| S2 | Valid requests answered without a 5xx while the primary provider is down | ≥ 99% (baseline: direct calls fail for the whole outage) | outage scenario test |
| S3 | Cost attributed to a team | 100% of ledger entries; ledger total = sum of provider-reported usage, to the micro-dollar | cost tests |
| S4 | Cross-tenant cache hits | 0 across every adversarial pair in the isolation tests | cache-key isolation tests |
| S5 | Requests that reach a provider without a spend cap in force | 0 | "no spend without a cap" tests |
| S6 | Bad model rollout: share of traffic that ever saw the bad model | ≤ the first canary step (5%), and rollback without a person | rollback test |
| S7 | Every guard has a planted bug that makes a test fail | 100% of the guards in section 7 | mutation-proof job |

## 5. Scope

**In:** per-tenant auth and quotas; routing and provider failover; prompt and semantic caching policy (cache keys
include tenant, model and prompt versions); per-team cost attribution; OpenTelemetry GenAI traces; a model-change
pipeline (eval gate, shadow, canary, automatic rollback); a model registry with deprecation dates.

**Out (this stage):** real providers and real spend (wait for the owner); a UI; streaming responses; tool calls;
multi-region; a persistent store (state is in memory, behind small interfaces); single sign-on. Each is listed as
Roadmap where it comes up.

## 6. Milestones and caps

Mock-phase milestones spend **$0**. The $3 total applies only to the later real-model runs, each with its own cap.

| Milestone | What | Done when | Cap |
|---|---|---|---|
| M0 | Plan, ADRs, SLOs, threat model, contract, runbooks, governance, pre-registered gate with sealed held-out hash | merged before any gateway code | $0 |
| M1 | Gateway core: auth, quotas, registry, mock providers, OpenAPI v1 | guard tests green in Actions; contract test green | $0 |
| M2 | Routing, failover, circuit breaker | outage scenario meets S2 | $0 |
| M3 | Caching policy and cost attribution | S3, S4 tests green | $0 |
| M4 | OpenTelemetry GenAI traces | span attributes asserted in tests; no prompt text in spans | $0 |
| M5 | Model-change pipeline with mock old and new models | good candidate promoted; bad candidate rolled back automatically | $0 |
| M6 | Planted-bug proofs for every guard; README with results from runs | mutation-proof job green (every mutant killed) | $0 |
| M7a | **Owner approval needed.** Live smoke: one tenant, one real model, 10 requests | usage matches the provider console | $0.25 |
| M7b | **Owner approval needed.** Eval gate on a real old and new model, public dataset, sealed split | gate report saved | $1.50 |
| M7c | **Owner approval needed.** Shadow and canary on replayed traffic with real models | rollout report saved | $1.00 |
| Reserve | Re-run of a flagged run only | | $0.25 |
| **Total** | | | **$3.00** |

A run stops itself at its cap (the gateway refuses to start in live mode without `AIP_SPEND_CAP_USD`). Passing a cap
needs a new approval.

## 7. Guards (each gets a test and a planted bug)

| Guard | What must be true |
|---|---|
| Tenant isolation | A tenant only sees its own usage, models and cached answers; an unknown or wrong key gets 401 |
| Quota enforcement | Requests per minute, tokens per day and the monthly budget are each refused with 429 once reached |
| Failover | A retryable provider failure moves to the next target; a non-retryable one does not; an open breaker is skipped |
| Cache-key isolation | A cache key changes when tenant, model, model version or prompt version changes |
| No spend without a cap | A tenant without a budget is refused before any provider call; live mode refuses to start without a cap |
| Rollback | A canary that breaches a pre-registered trigger returns 100% of traffic to the old model automatically |

## 8. Risks

| Risk | Effect | Mitigation |
|---|---|---|
| Mock providers flatter the design | Numbers don't transfer to real providers | README separates mocked from real; M7 repeats the measures live |
| I write the mock models and the eval cases | The gate can look better than it is | Thresholds and cases are registered before the models exist; the held-out split is sealed; the limit is stated wherever a gate number appears |
| The gateway becomes a single point of failure | One outage for every app | SLOs and an error budget; stateless design; runbook; "direct call" break-glass documented as Roadmap |
| Semantic cache returns another guest's answer | Privacy incident | Off by default; opt-in per tenant; tenant in every key; Stage 9 found answer caching unsafe for private answers, so the policy says where it may be used |
| OpenTelemetry GenAI conventions are still changing | Attribute names move | One module owns the names; ADR records the version used |
| CI-only testing slows the loop | Fewer iterations | Small pull requests; lint locally (not a test); full output kept as an artifact |
| Private-repo Actions minutes run out | CI stops | Linux runners only, short jobs, concurrency cancel; usage noted in the handoff |

## 9. Evidence rules

- Every number comes from a run recorded in `docs/verification-log.md`.
- The gate's evals and pass marks are in `gate/preregistration.md`, merged before the build.
- Real models and public datasets when the owner approves going live; synthetic data only where personal
  information would otherwise be needed.
