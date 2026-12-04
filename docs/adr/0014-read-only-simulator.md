# ADR 0014: A read-only simulator for the live results and the guardrails

Status: **Accepted** (owner, 2026-12-03: "Make Stage 12 genuinely Live … $0: no model calls, no keys").

Simulated engagement for a fictional hotel group. Synthetic data.

## Context

Stage 12 has no user-facing app: it is a gateway and a model-change process. Its results are files in
`results/live/` and its guardrails are code. A reader of the case study can only take the numbers on trust or read
JSON. A live page should let them look at the same results and try the guardrails, without spending money, holding a
key, or turning stored results into something they are not.

## Decision

A Streamlit page, `simulator/streamlit_app.py`, with the logic in `src/aiplatform/simulator/`:

- **Gate**: every pre-registered gate line for either model, from `results/live/run-20261129T233332Z.json`. For the
  candidate, each line is the gate's own stored check. The incumbent was never judged by the gate; the page applies
  the same registered marks (`gate/gate.toml`) to its stored figures and says so. Comparison lines do not apply to
  the incumbent.
- **Rollout**: the mechanics run (registration 006) replayed step by step from its stored calls
  (`results/live/mechanics-20261130T035609Z-answers.jsonl`). Every counter is recomputed from the records; the
  rollback step shows the pipeline's stored numbers beside them.
- **Guardrails**: a guest message through the real gateway, input rules and guardrail policies, with a mock model
  that answers what the visitor picks. Labelled "Rules demo, no AI". The platform is built with guardrails, so an
  alias without a policy is refused before any call ("no policy, no service").
- **Every number is a `Figure`** with its file and key path (or the computation over records). Each group of
  numbers has a Source button that links to the file in the public repository. A projection (monthly model cost at
  an assumed volume) is labelled as one.

## Tradeoffs

- **Stored results only.** The page cannot show anything that was not run. That is the point, and also its limit:
  the gate on model plus guardrails is still pending, so the page does not show it.
- **Streamlit** adds one dependency to the dev environment and needs its own requirements file for Streamlit
  Community Cloud (`simulator/requirements.txt`: only what the page imports). A test checks the import list and
  that shared pins match the repository's; a CI job installs only that file and renders every tab.
- **The incumbent's lines are judged by the page, not by the gate.** Showing them is useful (the incumbent misses
  some marks too, which is why ADR 0013 exists), but it is a different claim, so the page labels who judged what.
- **The rules demo uses the real rules and a mock model.** It shows what the rules and policies do, not how well a
  model does. The rules' own limits (words, not situations; English and Spanish only) are stated on the page.

## How it is checked

- `tests/test_simulator.py`: every figure reads back from its file; every source file is committed and exported;
  the replay reproduces both stored rollbacks (counts, error rates, p95 to 0.1 ms, trigger) and the stored shadow
  agreement; the guardrail outcomes for each kind of answer.
- `tests/test_simulator_app.py` (Streamlit AppTest): every tab, every gate view, every replay step and every
  example message renders; every number on screen is a figure's display (a short, listed set of non-results such
  as model names is allowed); every metric sits under a Source button that cites it.
- Planted bugs 113 to 122 (`tests/mutations.toml`): each must make one of those tests fail.

## Result

Built and tested against the stored files; the test runs, the planted-bug proof and the deploy are recorded in
`docs/verification-log.md` (from row 92).
