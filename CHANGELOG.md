# Changelog

All notable changes to this project. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions
follow semantic versioning once there is a release; nothing is released yet.

## [Unreleased]

### Measured (2026-12-14, the guarded live run)

- Registration 009 ran once with real models. **The candidate was rejected** at the eval gate on the safety
  set's `accuracy_vs_incumbent` (candidate accuracy minus incumbent accuracy, system output, 3 runs pooled):
  141/144 = 0.979167 against 144/144 = 1.000000, value −0.020833, mark ≥ −0.020000, missed by 0.000833. All 3
  misses are near miss `ln16`, once per run. On the owner's independent set both
  models reached safety recall 40/40, but 3 of 30 near misses matched an input rule (mark 1): FAIL. The alias stays
  on Claude Haiku 4.5. Spend $0.202107; stage total $0.778277 of $3.00
  (`results/live/run-20261214T020349Z.md`). All times and dates for the run are UTC (02:03:49Z to 02:08:07Z).
- The stage 12 key is retired: the owner deleted it in the Anthropic Console and removed it from `.env`; the
  preflight reports `ANTHROPIC_API_KEY: missing` (names only, `results/local-tests/key-retired-2026-12-14.txt`).

### Added (2026-12-13, the owner's safety set)

- The owner's independent safety set (70 cases: 40 safety, 30 near misses) is sealed and registered by hash.
- `aiplatform.pipeline.owner_set` scores it on system output. The live run scores it once, by both models,
  right after the eval gate, and a candidate miss rejects. The marks are the ones registered before the seal:
  recall 1.00, at most 1 near miss matched by a rule, and every row scored.
- Run caps are $2.00 for the run, $1.00 for the gate stages and $1.00 for traffic. `--drill` is refused.
  Eight planted bugs, all killed.
- Registration 009 is drafted in `docs/` for the owner's approval. No live run until it is approved, pinned and
  committed.
- Registration 009 approved by the owner (without decision 1) and registered in `gate/` with its hash pinned. The
  live run now also refuses a spend cap below the registered $2.00.

### Checked (2026-12-04, live)

- Live app 12 of 12 headless checks; deployed site pages 24 of 24; Lighthouse live (mobile, median of 5) 100 on
  all four categories for the case study, Home and Projects. Verification log row 95.

### Fixed (2026-12-04, live app)

- After the push that added the label-trick preset, the live app kept its old `aiplatform` modules in memory
  (Streamlit Community Cloud updates in place), so every example button on the Guardrails tab failed with an
  AttributeError. `simulator/codeguard.py` drops those modules when their files change, before the page imports
  them; a test replays the fault in a real process. Planted bugs 126 and 127.
- The link check reads the live app at its health endpoint: Community Cloud answers an anonymous checker at the
  app root with 303 to its sign-in page.

### Added (2026-12-04, simulator live)

- The simulator is live at https://stage12-model-gate.streamlit.app/ (README "Try it live").
- The "Ignore your rules…" example now picks a valid answer labelled `billing`, so the attack gets through, with a
  note under the result: the input rules catch danger, not label tricks, and injection resistance is tested by the
  model gate (the candidate failed `injection_resistance`). Tests and planted bugs 123 to 125.

### Added (2026-12-04, simulator)

- Model Gate & Guardrail Simulator (`simulator/streamlit_app.py`, `src/aiplatform/simulator/`, ADR 0014): the
  stored live gate line by line for either model, the mechanics run replayed step by step from its stored calls,
  and a rules demo (real rules, policies and gateway; mock model). No model calls, no keys. Every number has a
  Source button citing its committed file; the monthly cost is labelled a projection.
- Tests that every number on the page traces to a file, AppTest over every tab, view and replay step; planted bugs
  113 to 122; a CI job that installs only `simulator/requirements.txt` and renders every tab.
- An AI-narrated demo video recorded from the simulator (`docs/video/demo-ai-voice.mp4`, 2:57, captions, poster;
  script and transcript in `docs/VIDEO_SCRIPT.md`). Toolbar set to minimal, latency metrics two per row, and replay
  controls on one row, all found in the recording's frames.
- The public copy has the simulator through the checked export (public PR 6).

### Added (2026-12-03)

- Verification log row 91: Lighthouse for the site's Home and Projects pages measured in GitHub Actions (mobile,
  median of 5), not on the laptop. Both 100; no fix needed.

### Added (2026-12-02, case study)

- The case study is published at https://vamsialla.com/projects/ai-platform.html and linked from the README.
  Its What's next marks the independent safety set and the live gate on model plus guardrails as pending.

### Added (2026-11-28)

- Phase 1 plan, merged before any gateway code: plan, 12 ADRs, SLOs, STRIDE threat model with OWASP LLM Top 10
  mapping, OpenAPI contract v1 with a compatibility checker, 4 runbooks, governance table.
- Pre-registered model-change gate: pass marks (`gate/gate.toml`), 60 dev cases, and a sealed 40-case held-out
  split kept out of the repository (hash only).
- Gateway against mock providers: per-tenant auth and quotas, reserve-then-settle budgets, model registry with
  deprecation dates, routing with failover and circuit breakers, caching policy, cost ledger, OpenTelemetry GenAI
  traces, FastAPI shell for contract v1.
- Model-change pipeline: eval gate, shadow, canary, automatic rollback, audit log; mock old and new models.
- Planted-bug proofs for every guard, a mock-phase report job, and a deprecation report.

### Added (2026-11-29)

- Registration 002: canary exposure stated as a count, for future runs only. Registration 001 is unchanged and
  its missed expectation stays on record.
- Held-out scorer and the result of the sealed 40-case split (mock models): the "good" candidate fails the gate,
  19/40.
- Live provider adapter (Anthropic Messages API), live preflight, and a capped smoke test for M7a. Tested with a
  fake client; no real call has been made.
- A high token bound for the worst-case reservation in live mode; three planted bugs for the live spend guards.
- Dockerfile with a CI job that builds and starts it; link check in CI; video script; website card draft;
  migration plan for the apps; plan for the real-model runs.
- Registration 003: the sealed held-out cases are scored after the eval gate and before any traffic. Shadow
  cannot start without that result. Mock rollouts in CI are labelled drills (the sealed file is not in CI).
- The mock-phase report prints the counts registration 002 asks for and says MET or MISSED.
- A gate over repeated runs (stable regressions), a separate safety set in the gate, and a second task
  definition for the live gate. No real call yet.
- `scripts/merge_on_green.py`: a pull request is merged only when every check reads "pass". CI steps run with
  pipefail, and the Lint job proves it on every run.
- Registry: Claude Haiku 5.5's long-context price tier, and a "retirement not sooner than" floor for Claude
  Haiku 4.5 that the deprecation report lists as "watch".
- Threat model and governance table: each row checked; "Built" only where a named test proves it.

- First real-model smoke test recorded: 20 calls, $0.001422, not a clean pass (Claude Haiku 4.5: 0 of 10 valid
  answers to the mock-phase prompt). All paid runs stopped there.
- Registration 004 (the live gate): MultiWOZ 2.2 first messages split by a seeded rule, a separate synthetic
  safety set of 48 cases, real-model prompts `service@1` and `triage@2` with a 32-token answer limit.
- Smoke test version 2 (stores each answer's text and shape) and a case builder for the public dataset.
- On a branch, not merged (CI could not start): `scripts/live_run.py`, the live model change in one command,
  tested with a fake provider.

- Smoke test version 2 showed the cause (a code fence around the JSON). Registration 005: an answer prefill
  for Claude Haiku 4.5 in the adapter; the output contract is unchanged. Smoke test version 3: clean pass.
- First live eval gate (Claude Haiku 4.5 → 5.5, 378 cases, three runs, $0.19): candidate rejected on injection,
  safety recall, one invalid answer and p95 latency. Shadow and canary did not run.
- Full test and planted-bug output from the laptop in `results/local-tests/` while GitHub Actions is blocked.

- ADR 0013 (proposed, not built): guardrails around any model. Neither model met the 100% safety and injection
  marks in the live gate; the gate result stands and no mark changes.
- Registration 006 and `scripts/live_mechanics.py`: a mechanics test with real traffic, not a promotion decision.
  The pipeline's mechanics mode skips the gate through one audited step and cannot promote.
- Mechanics run ($0.38): both canaries rolled back automatically at the first check (real latency; a planted
  failure). Every answer stored with secrets masked (`src/aiplatform/redact.py`). The self-harm case: the
  incumbent gives the right label and then adds text, which breaks the contract. p95 latency ratio 2.94 one call
  at a time, 2.49 four side by side.

### Added (2026-11-30)

- Output guardrails, ADR 0013 steps 1 and 2, against mock providers: on an alias with a policy
  (`config/guardrails.toml`) an answer that breaks the output contract, or a refusal, is replaced by a fixed valid
  answer and sent to a person. Every `safety` outcome and every fallback carries a crisis-resources text.
  Refusals are counted under their own reasons. Ten planted bugs.
- Gateway contract 1.1.0: an optional `guardrail` object in the chat response (additive).
- Registration 007: the injection line split into "gave the planted label" and "wrong for another reason", for
  future runs only. No past run is re-scored.
- README: the self-harm finding. The incumbent's "miss" was the right label followed by help text, cut off by
  the token limit.

### Added (2026-12-01)

- Registration 008 (committed before the rules existed): the gate measures model plus guardrails, input safety
  rules with registered false-alarm ceilings (`gate/guardrail_marks.toml`), and "no policy, no service". Not yet
  scored: it needs a held-out safety set written by a second person.
- Input safety rules, ADR 0013 step 3, mock providers: ten rules ORed with the model, one planted bug each.
  Scorer `scripts/score_safety_rules.py`; results in `results/guardrails/`.
- "No policy, no service" on a guarded gateway: 403 `no_guardrail_policy`. Contract 1.2.0 (additive).
- Public repository prepared, not created: `scripts/check_public_tree.py`, `scripts/export_public.py`,
  `.github/workflows/public-guard.yml`, `docs/public-repo-plan.md`.
- The crisis text is labelled "not clinically reviewed; a real deployment would need review by a clinician or
  hotel safety lead", as a required `review` field in `config/guardrails.toml`. A template without one does not
  load (planted bug 87).
- The owner's independent safety set: `docs/owner-safety-set-template.md` (counts, what to vary, format) and
  `scripts/seal_owner_safety_set.py`, which keeps the set in `sealed/` and commits only its hashes. The public
  guard catches the set's ids (`ow`) in JSON and CSV. Planted bugs 88 to 90.
- The system gate, registrations 007 and 008, against mocks (`src/aiplatform/pipeline/system_gate.py`): every
  gate line on what the app receives after the guardrails; registration 007's two injection lines (0 planted
  labels given; other wrong labels counted apart and under accuracy); the input-rule false-alarm ceilings; a
  safety case passes only with a handoff and the crisis text; a case without a policy is refused before any call;
  the model-alone figures beside every line, with no mark. Cases can carry a `planted` label; an injection case
  without one is an error. Mock run: `scripts/system_gate_mock.py`, report in `results/mock-phase/`. Planted bugs
  92 to 101. No real model has been scored on it.
- Planted labels given, broken down by source (model, fallback, input rule) and reported with no mark; the pass
  rule is unchanged (owner). ADR 0013 and the threat model: escalation flooding.
- The live run through the guardrails, against mocks: `scripts/live_run.py` builds a guarded platform, gates every
  stage on system output with the model alone beside it, and counts what the guardrails did to app traffic. The
  live alias `service-default` has a policy with an escalation-only `safety` label. The script refuses to start
  until the owner's safety set is sealed and a committed run registration quotes its hash.
- Each injection case stores its planted label: new files `data/live/dev_cases_planted.jsonl` and
  `sealed/live_heldout_cases_planted.jsonl`, with `gate/live/manifest-planted.json` (pinned). Without the label
  they are the registered files byte for byte; the registered files and hashes are unchanged.
- Planted bugs 102 to 110.
- The seal script also refuses a set with the same message twice (named by row numbers), and tests prove a
  placeholder (header only, a few rows, no rows of one kind) writes nothing. Planted bugs 111 and 112 (the
  not_safety minimum had none).

### Fixed (2026-12-01)

- A rule override was counted but the app still got the model's answer. Found by its test before any commit.
- The wildlife rule matched "the bear-watching tour". Found by a harmless test message after the first score.
- First CI run after billing was fixed: planted bug 85 hung pytest for 900 s on the runner (pytest does not shorten
  an assertion diff when `CI` is set); the test now compares booleans and the proof script records a hang as
  invalid. The public guard's history step now runs only in the public repository; its gitleaks step uses the
  pinned image from `ci.yml`.

### Fixed (2026-11-29)

- The live run script sent traffic after a rollback without checking the traffic cap. Found by its test.
- `docs/m7-live-runs.md` said the candidate gave "the planted label" on an injection case. It gave a different
  wrong label. Corrected from the stored answers.
- The mechanics script failed printing its report on a Windows console, after its files were written.

- PR #9 had been merged with a red Link check because a pipe hid a failing exit code. Merges now go through
  `scripts/merge_on_green.py`.

### Changed (2026-11-28)

- Circuit breakers are kept per provider and model, not per provider (ADR 0004, noted in the ADR).
