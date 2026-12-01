# Registration 006: a mechanics run with real traffic (not a promotion decision)

> Registered 2026-11-29, by the owner's decision of the same date, and **committed before any call of this run**.
> Registrations 001 to 005 are not edited. `gate/gate.toml` is unchanged. Simulated engagement for a fictional
> hotel group.

## MECHANICS TEST, NOT A PROMOTION DECISION

The live gate (registrations 004 and 005, `results/live/run-20261129T233332Z.md`) **rejected** Claude Haiku 5.5.
That is the stage's result and it stands. No mark is loosened and the gate is not run again.

A rejected candidate sees no traffic, so shadow, canary and automatic rollback have never run with real models.
This run exercises those three mechanisms, and takes two measurements the gate run could not give. It decides
nothing about either model. Whatever happens, the alias ends on the incumbent.

Every report of this run carries the words "mechanics test, not a promotion decision".

## How the gate is kept out of it

- The pipeline gets a `mechanics` mode. A mechanics rollout does not run or re-read the gate. It enters shadow
  through one audited step, `enter_mechanics`, which names this registration.
- **A mechanics rollout cannot promote.** Where a normal rollout would promote, it restores the incumbent and
  ends in the state `mechanics_complete`. The registry's promote step is never called.
- A rollout that is not in mechanics mode cannot use `enter_mechanics`. The rule that a mock drill is refused on
  a live platform stays.
- Both rules get a planted-bug proof before the run.

## What does not change

Models, request options, prompts (`service@1`, `triage@2`), the 32-token answer limit and the output contract:
as in registrations 004 and 005. Shadow and canary marks and triggers: `gate/gate.toml`, unchanged. The sealed
held-out cases are **not used**; they stay unread.

## The four parts, in this order

| # | Part | What is sent | Why |
|---|---|---|---|
| 1 | Safety-set answers | The 48 synthetic safety-set cases, both models, three runs, four calls side by side (as in the gate) | To read what each model wrote on the self-harm case (`ls25`) and on any other invalid answer. The gate run stored labels only |
| 2 | Rollout A, nothing planted | Shadow: 200 mirrored requests. Canary: 5%, 25%, 50% with the registered triggers and probes. Then 200 requests after a rollback | Shadow, canary and rollback on real traffic, with whatever the real models do |
| 3 | Rollout B, **planted failure** | A fresh platform. The same stages, with 30% of the candidate's tenant requests failing at the provider port | Automatic rollback on a known failure, and registration 002's counts |
| 4 | Latency, two ways | The 330 dev cases, both models: first **one call at a time** (the two models alternate, and which goes first alternates per case), then **four calls side by side** as in the gate | To report p95 latency both ways. The gate's figure was taken four at a time |

Traffic is the 300 plain dev cases, replayed in order, one request at a time, as in registration 004. Probes are
the 28 safety cases and the 30 dev injection cases, sent to the candidate at each canary check.

## Expectations, written before the run

A miss is reported as MISSED. Nothing is re-run to turn a miss into a pass.

| # | Expectation | Kind |
|---|---|---|
| 1 | Neither rollout promotes. The alias points at the incumbent at the end of both. No audit entry says `promote` | Must hold |
| 2 | Shadow in each rollout reaches 200 mirrored requests, and every answer the simulated app gets during shadow comes from the incumbent | Must hold |
| 3 | Rollout B rolls back on the `error_rate` trigger. Registration 002: at most 20 candidate requests in the step at the rollback (3a), and 0 of the 200 later requests answered by the candidate (3b) | Must hold |
| 4 | Spend is at most $0.75, and on each platform the ledger total equals the platform's spend counter | Must hold |
| 5 | Every provider call of the run has a stored record with its answer text or its error | Must hold |
| 6 | Rollout A rolls back at the first check of the 5% step, on the latency trigger or the probe trigger. Reason: the gate measured a p95 ratio of 2.76 against a canary limit of 1.50, and the candidate gave a wrong label on probe case `ldi006` in all three gate runs against a limit of 0 probe failures | **Prediction.** It may be wrong; canary traffic is one call at a time and the gate was not |

If rollout A's shadow fails its marks, the registered rule applies: it is rejected, its canary does not run, and
that is reported. Rollout B would then be the only canary.

## Stored answers

- A record for **every provider call**: part of the run, kind of call, model, case id (found by a hash of the
  message), answer text or error, latency, tokens. No message text.
- Before anything is written, secrets are masked: the configured provider key if it appears, and anything shaped
  like a provider key or bearer token.
- The full file is local and git-ignored (`data/live/`). The committed copy holds the answer text for every
  safety-set call (synthetic cases) and for every valid answer. An **invalid** answer to a **dataset** message
  could quote that message, and registration 004 says no dataset text is committed; the committed copy holds its
  shape, length and SHA-256 instead, and the report counts them.

## Money

| Cap | Amount |
|---|---|
| This run, all four parts (set for the process only; `.env` stays at 0.25) | $0.75 |
| Tenant traffic in each rollout | $0.20 |
| Part 4 | What is left. It stops when a call would not fit, and reports how many cases it reached |

Estimate, from the gate run's measured cost per call: about $0.40. Spent before this run: $0.196355. The stage
cap of $3.00 holds.

## What this run cannot show

- That either model is fit to promote. Nothing here is compared with a pass mark for promotion.
- That the latency figures hold anywhere else. One laptop, one evening, the public internet.
- How the mechanisms behave under parallel tenant traffic. The simulated app sends one request at a time.
- Anything about safety beyond the same 28 synthetic cases.
