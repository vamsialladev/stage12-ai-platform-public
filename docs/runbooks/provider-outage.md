# Runbook: provider outage

**Who acts:** platform on-call. **Written before the build (2026-11-28); never used on a real incident.**

## How you find out

- Alert: availability burn (see `docs/slos.md`), or a jump in 503 `no_provider_available`.
- Traces: attempt spans with `error.type` of `unavailable`, `timeout` or `server_error` for one
  `gen_ai.provider.name`; `aip.route.failover = true` on gateway spans.

## First 5 minutes

1. Confirm it is the provider, not the gateway: failures should be on one provider's attempt spans while the other
   provider's spans succeed. Check the provider's status page.
2. Check the breaker: after 3 consecutive failures the gateway skips that provider for 30 seconds at a time. If
   requests still succeed with `failover = true`, the system is doing its job. Do not change anything yet.
3. Check which models have **no fallback route**. Those return 503. Tell the affected app teams.

## If failover is working

- Watch the fallback provider's rate limits and latency. Its prompt-cache savings start from zero, so cost per
  request rises; watch tenant budgets.
- Pause any model rollout in progress: canary data during an outage is not comparable.

## If both targets are failing

1. The gateway answers 503 with `Retry-After`. Apps should show their own fallback message.
2. Do not point an alias at a different class of model by hand. That is a model change and skips the gate. If the
   business asks for it, use the emergency path in `bad-model-rollout.md` and record who approved it.

## Recovery

- The breaker lets one trial request through after the cool-down; a success closes it. No manual step.
- Confirm `failover` returns to false and p95 returns to normal.

## Afterwards

- Record: start, end, share of valid requests that got a 5xx, error budget spent, models without a fallback.
- If the outage exceeded the budget, apply the error budget policy.
