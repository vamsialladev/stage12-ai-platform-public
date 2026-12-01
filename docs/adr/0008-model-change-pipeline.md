# ADR 0008: Eval gate, then shadow, then canary, with automatic rollback

Status: Accepted (2026-11-28, decided while owner away)

## Context

Models get retired and replaced. Today a model swap is a config edit that sends 100% of traffic to the new model at
once. A bad swap is found by users.

## Decision

Apps call an **alias** (for example `triage-default`). The alias points at one incumbent model. A candidate moves
through fixed states, each written to an audit log:

`proposed → gate_passed → shadow_passed → canary (5% → 25% → 50%) → promoted`, or `rejected` / `rolled_back`.

1. **Eval gate (offline).** Candidate and incumbent answer the same registered cases. Pass marks are in
   `gate/preregistration.md`. A failure ends the rollout before any traffic.
2. **Shadow.** Live requests still get the incumbent's answer. A copy goes to the candidate; its output is compared
   and recorded, never returned. Shadow cost is billed to the platform team.
3. **Canary.** A fixed share of requests, chosen by a hash of the request id, gets the candidate's answer. The share
   only grows after the minimum sample passes the checks.
4. **Automatic rollback.** If a registered trigger is breached at any check, the alias returns to the incumbent at
   100% in the same step, with no person involved. A rolled-back candidate cannot be promoted without a new gate run.

Promotion changes the alias's model id and version, which also invalidates cached answers (ADR 0005).

## Alternatives considered

| Option | For | Against |
|---|---|---|
| Offline evals only, then switch | Simple | Evals miss traffic shape, latency under load and provider errors |
| Canary without shadow | Faster | The first users to see a bad model are real users; shadow costs only money |
| Blue-green switch with manual rollback | Familiar | Rollback waits for a person to notice |
| Per-tenant opt-in to the new model | App teams control timing | Every team repeats the work; models linger past retirement |

## Consequences

A model change takes longer and shadow doubles model cost while it runs. Checks need a minimum sample, so
low-traffic aliases move slowly. The canary split is by request, not by user, so one user can see both models
(acceptable for stateless requests; sticky splits are Roadmap).

## What would change this

An alias with too little traffic to fill a canary step in a day (replay recorded traffic instead), or a provider
retirement date closer than the pipeline's duration (documented emergency path in the bad-rollout runbook).
