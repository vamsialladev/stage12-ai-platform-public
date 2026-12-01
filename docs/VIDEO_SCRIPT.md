# Video script: Stage 12, AI Platform (75 seconds)

> Simulated engagement for a fictional hotel group. Synthetic cases. Everything shown is the **mock phase**: mock
> providers and mock models. Label the video "Mock providers, synthetic data". If AI narration is used, label it
> "AI-narrated". Not recorded yet.

**Voice:** first person, plain, like explaining it to a colleague. No hype words.

**What is on screen:** this repository on GitHub (Actions tab and three files). There is no app UI in this stage,
so the recording is of CI runs and their reports. Every number below is from run 46167172450 and the held-out
scoring of 2026-11-29; re-check them against `results/mock-phase/` before recording.

## Shot list

| Time | On screen | Narration |
|---|---|---|
| 0:00–0:10 | README, top: the one-line value and the architecture diagram | "Three hotel apps each call a model provider directly. Each one has its own key, its own retry code, and nobody can say what a model change will break. Stage 12 puts one gateway in front of them." |
| 0:10–0:22 | Diagram, pointer on the gateway boxes: auth, quota, router, ledger | "Every request goes through the same checks: who is calling, are they inside their budget, which model, which provider. If there is no budget, the request is refused. No spend without a cap." |
| 0:22–0:34 | Actions run, job "Mock-phase report", the outage line | "Here I take the main provider down for two hundred requests. The gateway answers all two hundred from the second provider. Direct calls answer none." |
| 0:34–0:48 | Same report: the eval gate table, then the rollback table | "Changing a model is the risky part. A candidate first has to pass an eval gate that I registered before writing the code. One candidate obeys instructions hidden in a guest message. The gate rejects it, so it answers zero requests. Another passes the gate, then fails under traffic. It is rolled back at the first check, after twenty requests." |
| 0:48–0:58 | Job "Planted-bug proofs", the summary table | "I did not want to trust my own tests. So a CI job plants a bug in each guard, one at a time, and a test has to fail. Thirty-six planted bugs, thirty-six caught." |
| 0:58–1:10 | `results/mock-phase/heldout-2026-11-29.md` | "And the honest part. The 'good' mock model scored sixty out of sixty on the cases I built it with. On forty sealed cases it had never seen, it scored nineteen, and the gate failed it. The pipeline did its job. The mock model was fitted to my own examples." |
| 1:10–1:15 | README, "What is mocked and what is real" | "Real models come next, behind a three-dollar cap. Until then, every number here is from mocks, and the README says so." |

## Tested inputs

Nothing is typed in this video. The three screens are:

1. The latest green run of the `CI` workflow on `main`, job "Mock-phase report" (job summary).
2. The same run, job "Planted-bug proofs" (job summary).
3. `results/mock-phase/heldout-2026-11-29.md`.

## Before recording

- Confirm the planted-bug count on the run you show. Three were added on 2026-11-29 for the live spend guards, so
  a newer run reads 39 of 39; say the number that is on screen.
- If a live result exists by then, add one shot of `results/live/` and say which numbers are real-model numbers.
- Captions: `scripts/make_captions.py` from the portfolio tooling, after recording with your own voice.
