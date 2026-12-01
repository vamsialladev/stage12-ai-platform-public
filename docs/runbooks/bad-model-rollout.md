# Runbook: bad model rollout

**Who acts:** platform on-call; the model-change owner. **Written before the build (2026-11-28); never used on a
real incident.**

## How you find out

- The pipeline rolled back by itself: the audit log has a `rolled_back` entry with the trigger that fired.
- Or an app team reports worse answers while a canary is running or after a promotion.

## If the pipeline already rolled back

1. Confirm the alias points at the incumbent at 100% (`GET /v1/models`, audit log).
2. Read the trigger and its numbers in the audit entry (error rate, p95, contract-invalid rate, guardrail probe).
3. Leave the candidate in `rolled_back`. It cannot be promoted without a new gate run. Do not re-run the canary
   "to see if it happens again" on live traffic; use shadow.
4. Tell the app teams: which alias, how long, what share of requests saw the candidate.

## If a problem is reported and no trigger fired

1. Roll back by hand through the pipeline's rollback command (same code path as the automatic one; it writes the
   audit entry with your name and reason).
2. Then find out why no trigger fired. Usually the failure is one the triggers do not measure (for example tone or
   a wrong fact). Add a gate case that fails on it before the next attempt. Do not loosen or delete an existing case.

## If the problem appears after full promotion

1. The previous model stays in the registry until its retirement date. Point the alias back through the pipeline's
   rollback command.
2. Cached answers from the bad model are unreachable after the alias changes (the model id is in every cache key).

## Emergency path: the incumbent is being retired and the candidate keeps failing

1. Do not skip the gate. Pick the next candidate and run the gate.
2. If the retirement date arrives first, the model-change owner and the affected app owners may approve a
   promotion with a failed non-safety metric. Safety and injection pass marks are never waived.
3. The approval, the failed metric and the reason go into the audit log and the incident record.

## Afterwards

Record: alias, candidate, stage reached, trigger, exposure (requests that got the candidate), time to rollback, and
the gate case added.
