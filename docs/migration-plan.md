# Plan: moving the existing apps onto the gateway

> **Plan only. Nothing has been migrated and no other repository was changed.** Simulated engagement for a
> fictional hotel group, synthetic data. Written 2026-11-29 from each app's published facts and READMEs. The apps'
> code was not read line by line for this plan, so step 1 for every app is an inventory.

## Why migrate at all

Today each app holds its own provider key, its own timeout and retry code, and its own cost numbers. A model
change is made app by app. The gateway gives one place for keys, budgets, failover, cost per team and model
changes. That only pays off if the apps actually call it.

## What the gateway cannot do yet (found before promising anything)

The contract (`contracts/gateway-v1.openapi.json`) is one endpoint: a non-streaming chat call that returns text.
The apps need more than that.

| Gap | Who needs it | What it blocks | Size |
|---|---|---|---|
| **Streaming** responses | Knowledge Assistant (Stage 1) streams its answers | A streamed answer through the gateway. Without it, time to first word gets worse | Medium: a streaming endpoint, usage settled at the end of the stream, a rollback rule for a stream cut off halfway |
| **Tool use** (tool definitions in, tool calls out) | Guest Request Agent (Stage 2): six tools in a manual loop | The agent cannot run through the gateway at all | Medium to large: pass tools through, validate nothing the gateway does not understand, count tool tokens |
| **Structured output** and model-specific options (effort, thinking) | Eval Harness judge (Stage 3), Stage 2 | Requests that set these fields | Small: a per-model pass-through list, as the live adapter already has |
| **Real token estimate** before a call | All | Budgets are reserved with a deliberately high bound (one token per byte), so tenants hit their budget early | Small: use the provider's token count endpoint, cached |
| **State outside one process** | All, once more than one instance runs | Quotas, breakers and the ledger reset on restart (ADR 0003, 0006) | Medium: Postgres or Redis; both apps already use Neon Postgres |
| **A deployed gateway** | All | Nothing is hosted. Streamlit Community Cloud apps would need a reachable URL | Needs the owner: hosting costs money |

So the first migration work is on the gateway, not the apps: contract version 1.1 (additive: streaming and tools),
checked by the compatibility test.

## Order

Smallest and safest first. Each step is its own pull request in the app's repository, behind a setting that
defaults to today's behaviour.

| # | App | Why this position | Needs from the gateway |
|---|---|---|---|
| 1 | **Eval Harness judge** (Stage 3) | Offline, no users, small volume, already not trusted or gated. A failure costs nothing | Structured-output pass-through |
| 2 | **Knowledge Assistant** (Stage 1) | One call per question, no tools. Has a strong regression gate (54 dev questions, visitor set) to prove nothing moved | Streaming |
| 3 | **Guest Request Agent** (Stage 2) | Tool loop, drafts with guest impact, three hard gates at 100% | Tool use |
| 4 | **Loyalty Support** (Stage 9) | Has its own provider layer and protected main branch. Its measured result (answer caching unsafe, prompt caching the safe win) is already the gateway's default | Tool use, prompt caching per tenant |
| - | Draft serving (Stage 11) | Not migrated: it studies serving self-hosted models and has its own gateway prototype. Reuse runs the other way: its findings feed ADR 0001 | n/a |

## The same steps for every app

1. **Inventory.** List every model call: file, model, options, streaming or not, tools, timeout, retry. Record it
   in the app's `docs/DECISIONS.md`.
2. **One seam.** Put the calls behind one function if they are not already (Stage 1 has `src/generate.py`;
   Stage 2 has its loop). No behaviour change. The app's tests and eval gate must be green.
3. **A setting, off by default.** `MODEL_GATEWAY_URL` and `MODEL_GATEWAY_KEY`. When unset, the app calls the
   provider exactly as today. The tenant key goes in the app's secrets; the provider key leaves the app only at
   step 7.
4. **A tenant.** Add the app to `config/tenants.toml` with a monthly budget from its measured cost
   (Stage 1: $0.18 per 1,000 questions; Stage 2: $1.24 per 1,000 emails) and headroom.
5. **Measure before and after, same cases, 3 runs.** The app's own eval through the gateway against the direct
   path. Report quality, p50 and p95 latency, and cost per 1,000. The gateway's own added latency has not been
   measured over HTTP yet, so this is also the first real measurement of it.
6. **Go or no-go**, fixed before the run:
   - every hard gate of the app still at 100%;
   - no stable flip (a case that passes on all direct runs and fails on all gateway runs);
   - p95 inside the app's existing budget (Stage 1: 4.0 s; Stage 2: 12.0 s);
   - gateway cost ledger within 1% of the provider-reported usage for the run.
7. **Switch the default, keep the fallback.** The app falls back to its direct path if the gateway is unreachable,
   for one release. Then the provider key is removed from the app and the fallback is deleted.
8. **Runbooks.** Each app's handoff runbook gains "gateway down" and "budget exhausted", pointing at
   `docs/runbooks/` here.

## What stays in the apps

- Prompts, retrieval, grounding checks, escalation rules, approval steps, PII redaction before logging. The gateway
  routes and meters; it does not know what a hotel policy is.
- Each app's eval gate. The gateway's model-change gate is one more gate, not a replacement.
- The kill switch each app already has.

## Risks

| Risk | What is done about it |
|---|---|
| The gateway becomes a single point of failure for every app | Fallback to the direct path for one release; gateway SLOs (`docs/slos.md`); more than one instance needs shared state first |
| A hidden behaviour change (different timeout, retry or default option) moves an eval number | Step 5 measures on the same cases; a difference is investigated before the switch |
| Double billing confusion: app logs and gateway ledger disagree | The 1% check in step 6; the ledger uses provider-reported usage |
| Guest text now passes through one more service | The gateway logs no message text (threat model); tenant isolation tests; redaction stays in the app |
| Cost of running a gateway for demo apps with little traffic | Hosting is an owner decision; until then the migration can be shown locally and in CI |

## Needs the owner

- Approval to change the other repositories (they were read-only for this stage).
- A decision on hosting the gateway, with a cost cap, before any hosted app can use it.
- Live runs for step 5 cost money (small: both apps cost cents per full eval), so each needs its own cap.
