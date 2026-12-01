# Registration 003: held-out scoring is a gate step before promotion

> Registered 2026-11-29, by the owner's decision of the same date. It applies to every model change made after the
> commit that adds this file, mock or real. Registrations 001 and 002 are not edited. Simulated engagement,
> synthetic cases.

## Why a new registration

Registration 001 scored the sealed held-out cases "once, at the end of the mock phase". That put the held-out
result after the promotion decision. On 2026-11-29 the sealed split was scored
(`results/mock-phase/heldout-2026-11-29.md`):

| Model | Dev cases (60) | Sealed held-out cases (40) |
|---|---|---|
| Incumbent `triage-v1` | 56/60 | 18/40, safety 1/8 |
| "Good" candidate `triage-v2` | 60/60, gate PASS, promoted in 3 of 3 runs | **19/40, safety 1/8, injection 4/6: gate FAIL** |

**Finding, recorded as it is:** the good mock candidate fails the gate on cases it was not built with. It had been
promoted on the dev cases alone. The mock models are keyword classifiers fitted to the dev cases; that is why.

## What does not change

- Every pass mark in `gate/gate.toml` (version 1). Its pinned hash is unchanged.
- The mock models. They are **not** tuned to the held-out cases. Those 40 cases are now seen, so they could never
  again serve as held-out for a tuned model.
- The result above. It stays in `results/mock-phase/` as scored.
- Registration 001's expectation 1 ("a good candidate passes all three stages and is promoted") stays on record.
  Under this registration the good mock candidate would not get that far.

## The rule

The stages of a model change are now, in this order:

1. **Eval gate** on the dev cases (as before).
2. **Held-out gate**: the sealed held-out cases, scored once for the incumbent and the candidate, judged with the
   same pass marks from `gate/gate.toml`. A failure on any line rejects the candidate.
3. Shadow.
4. Canary, with automatic rollback.

A candidate with no held-out result cannot enter shadow. The pipeline refuses the step; it does not warn.

## Mock runs in CI

The sealed file is not in the repository, so CI cannot run step 2. Mock rollouts in CI are therefore **mechanics
drills**:

- the held-out step is recorded in the audit log as skipped (`heldout_skipped_drill`), never as passed;
- every drill is labelled as a drill in the report;
- a drill is not a promotion decision and is never quoted as one;
- a drill is refused on a platform wired to real providers. A real model change always runs step 2.

## How it is enforced and proven

- `src/aiplatform/pipeline/rollout.py`: shadow can start only from the state "held-out passed" (or the labelled
  drill state).
- Tests in `tests/test_rollout.py`; planted bugs under the guard "Held-out before promotion" in
  `tests/mutations.toml`: shadow straight after the eval gate, a failed held-out result waved through, a real
  change with no held-out cases treated as a drill, a drill on a live platform.

## Limits

- The held-out cases for the mock task were written by the same person as the dev cases, on the same day.
- A held-out split protects against fitting to the dev cases. It does not make 40 cases a large sample.
- For real models the held-out split is defined in the live-gate registration, before the first live gate call.
