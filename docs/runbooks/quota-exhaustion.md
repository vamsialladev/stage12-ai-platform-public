# Runbook: quota exhaustion

**Who acts:** platform on-call with the app team. **Written before the build (2026-11-28); never used on a real
incident.**

## How you find out

- The app team reports 429s, or an alert fires on a tenant's 429 rate.
- The error body names the limit: `rate_limited` (requests per minute), `quota_exceeded` (tokens per day) or
  `budget_exceeded` (monthly budget). `Retry-After` says when the window resets.

## Decide what kind it is

| Sign | Likely cause | Action |
|---|---|---|
| `rate_limited`, short bursts | Normal peak or a retry storm | Check the app's retry policy first; raise the limit only with a traffic reason |
| `quota_exceeded` early in the day, one tenant | A loop or a batch job | Ask the app team what changed; do not raise the quota to make a loop go faster |
| `budget_exceeded` before month end | Real growth, a pricier model, or lost cache savings | Go to `cost-spike.md` |
| 429s for a tenant with almost no traffic | Missing or zero budget (fails closed) | Fix the tenant record by pull request |

## Raising a limit

1. The app team states the reason and the expected volume.
2. The platform team changes the tenant record by pull request. The budget owner for that team approves a budget
   change.
3. Never remove a budget. A tenant without a budget is refused by design.

## What not to do

- Do not share another tenant's key to get around a limit.
- Do not turn on an answer cache to save tokens without the app team confirming the route is safe to cache
  (`docs/adr/0005-caching-policy.md`).

## Afterwards

Record the tenant, the limit, the cause and the change. Three exhaustion events for the same cause means the limit
or the app design is wrong.
