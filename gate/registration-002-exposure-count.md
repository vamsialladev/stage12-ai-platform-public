# Registration 002: canary exposure stated as a count

> Registered 2026-11-29, by the owner's decision of the same date. It applies **only to runs made after the commit
> that adds this file**. Registration 001 (`gate/preregistration.md`, 2026-11-28) is not edited. Simulated
> engagement, synthetic cases.

## Why a new registration

Registration 001, expectation 3, said that when a latent-bad candidate is rolled back during the canary, "the share
of requests it answered stays at or below the step it was on".

Run 46167172450 (mock) missed that: the candidate answered 20 of 379 canary requests, 5.3% against the 5% step, in
12 of 12 runs. **That result stays recorded as MISSED.** It is not re-scored under this file.

The expectation was badly specified. The canary split is a hash of the request id, so a 5% step gives about 5% on
average, above 5% about half the time. The share at the first check is set by the hash, not by the rollback logic.
What the rollback logic controls is a count: how many requests the candidate answers before a check stops it.

## What does not change

- Every pass mark in `gate/gate.toml` (version 1). Its pinned hash is unchanged.
- The rollback triggers, the canary steps, the first check after 20 candidate requests, the check every 20.
- Expectations 1 and 2 of registration 001.

## Expectation 3, version 2 (replaces expectation 3 for future runs)

A latent-bad candidate that passes the eval gate but fails under traffic is rolled back automatically during the
canary, and both of these hold:

| # | Bound | Pass mark |
|---|---|---|
| 3a | Candidate requests answered in the step where the rollback happens, when the failure is present from the start of that step | at most `min_requests_before_check` = **20** |
| 3b | Candidate requests answered after the check that triggers the rollback | **0** |

In general, for a rollback at check number k of a step, the candidate has answered at most
`min_requests_before_check + (k - 1) × check_every` requests in that step.

The exposure share (candidate requests ÷ all canary requests) is still reported in every run, next to the step
size, as a description. It is not a pass mark.

## How it will be measured

`scripts/mock_phase_report.py` will report, for every planted canary failure and seed: the candidate request count
in the rollback step, the check number, and the candidate request count after the rollback. A run meets 3a and 3b
only if every row does. The code that reports these counts is written after this file is committed.

## Limits

- The same person wrote the first expectation, saw it missed, and wrote this one. The count bound follows from the
  registered check schedule, which was fixed before any run, but it was chosen after seeing a result. That is why
  the first result stays on record as missed.
- Mock models and mock providers. This says nothing about a real model.
