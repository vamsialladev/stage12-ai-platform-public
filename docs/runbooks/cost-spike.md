# Runbook: cost spike

**Who acts:** platform on-call with the team's budget owner. **Written before the build (2026-11-28); never used on
a real incident.**

## How you find out

- A tenant hits `budget_exceeded` early, or the daily cost report for a team is well above its normal day.
- The budgets already cap the damage: no tenant can pass its monthly budget. This runbook is about finding the
  cause.

## Find the cause (in this order)

1. **Who:** `GET /v1/admin/costs` gives cost per team and per model. One team or all of them?
2. **Volume or price per request?** Compare request count and tokens per request with the previous week.
   - More requests: a loop, a retry storm, a batch job, or abuse of a leaked key.
   - More tokens per request: a prompt change (check `aip.prompt.version` on the spans) or longer inputs.
   - Same tokens, higher cost: a model change (check the audit log), failover to a pricier provider, or lost
     prompt-cache reads (cached input tokens fell).
3. **Leaked key?** Requests from an unexpected source, at odd hours, with unfamiliar prompt versions. If so, remove
   the key's hash from the tenant record and issue a new key.

## Contain

| Cause | Action |
|---|---|
| Loop or retry storm | The per-minute limit is already slowing it; ask the app team to stop the job; lower the tenant's limit by pull request if needed |
| Leaked key | Revoke the key hash; issue a new key; review the ledger for that key's period |
| Model change | If it is a canary, the cost trigger should have fired; roll back through the pipeline and check the trigger |
| Failover | Expected during an outage; note it and watch the budget |
| Prompt change | The app team decides: revert the prompt or accept the cost |

## What not to do

- Do not raise a budget to make the alert go away before the cause is known.
- Do not switch a tenant to a cheaper model by hand. That is a model change and goes through the gate.

## Afterwards

Record: team, period, extra cost in dollars from the ledger, cause, and the fix. If the platform's own shadow
traffic caused it, the cost is on the `platform` team and the shadow sample rate should be lowered.
