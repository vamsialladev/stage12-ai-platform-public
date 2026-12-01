# Registration 005: a raw-JSON request option for the incumbent model

> Registered 2026-11-29, by the owner's decision of the same date, **before any live gate call**. It amends one
> line of registration 004 and nothing else. Registrations 001 to 004 are not edited. Simulated engagement for a
> fictional hotel group.

## Why

Registration 004 was void unless the second smoke test passed. It did not
(`results/live/smoke-20261129T232919Z.md`, 30 calls, $0.002350):

| Model | Valid answers | Answer shapes |
|---|---|---|
| Claude Haiku 4.5 | 2 of 15 | 13 wrapped in a code fence, 2 raw JSON |
| Claude Haiku 5.5 | 15 of 15 | 15 raw JSON |

This time the answers were stored, so the cause is seen, not inferred: Claude Haiku 4.5 wraps its JSON in a
` ```json ` fence even when the prompt says "no code fences". The JSON inside each fence is well formed; the
wrapping breaks the output contract.

## The owner's decision

Do not loosen the output contract. Give the model a request option that forces raw JSON, then run the smoke test
again with the same cap.

## What changes

One line of registration 004, "Model request options":

| Model | Registration 004 | Now |
|---|---|---|
| Claude Haiku 4.5 | no extra field | **an answer prefill of `{`**: the request ends with an assistant turn holding `{`, and the gateway's adapter puts that character back in front of the returned text |
| Claude Haiku 5.5 | thinking off, effort low | unchanged. It rejects a prefill and does not need one |

It is a per-model option in the gateway's adapter (`src/aiplatform/providers/anthropic_live.py`), not a prompt
change. Callers and prompts stay the same.

## What does not change

- The output contract: an answer is valid only if the whole answer parses as JSON with a label from the list. JSON
  inside a code fence is still invalid.
- The prompts `service@1` and `triage@2`, their hashes and the 32-token answer limit.
- The cases, the split, the safety set, the pass marks, the three runs, the stages, the caps, the rules for the
  run: all as in registration 004.

## Precondition

A clean pass of `scripts/live_smoke.py` version 3 (the same 30 calls, with this option). `scripts/live_run.py`
refuses to start without it. If that smoke test is not clean, nothing else runs.

## Limits

- The option makes this deployment of Claude Haiku 4.5 JSON-only. Every task in this stage answers in JSON. A
  gateway serving free-text requests could not set it per model; it would have to be set per route.
- The two models are no longer called the same way. That is what a real model change looks like: the request
  options belong to the model, and the registry and adapter exist to hold them. The comparison is between two
  deployments, each configured to meet the same contract.
- The prefill was chosen after 25 smoke answers from Claude Haiku 4.5 (10 of them under the mock-phase prompt,
  whose text was not stored). No gate case, dataset message or safety case was among them.
