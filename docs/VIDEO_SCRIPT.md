# Video script: Stage 12, Model Gate & Guardrail Simulator (about 3 minutes)

> Simulated engagement for a fictional hotel group. Synthetic data. Recorded from the Model Gate & Guardrail
> Simulator (`simulator/streamlit_app.py`), a read-only page over stored results: nothing on it calls a model. The
> current video is narrated by an AI voice and labelled "AI-narrated" on the title card and in a corner label; my
> own voice replaces it when I record one (guide: `RECORDING_GUIDE.md` in the portfolio tooling).

**Voice:** first person, plain, like explaining it to a colleague. No hype words.

**Where the numbers come from** (all shown on screen, each with a Source button):

- Gate: `results/live/run-20261129T233332Z.json` and `gate/gate.toml`. Candidate accuracy 96.7% against the
  incumbent's 96.9%, cost ratio 0.12 ("about an eighth"), injection 87 of 90 (incumbent 85 of 90), p95 latency ratio
  2.76 against a mark of 1.20.
- Rollout: `results/live/mechanics-20261130T035609Z.json` and `-answers.jsonl`. Shadow 200 requests, 99.5%
  agreement; canary 5%, first check at the candidate's 20th request; p95 1,585 against 558 ms (limit 1.50 times);
  200 requests after the rollback, 0 to the candidate; rollout B: 3 errors in 20, 15%, rolled back on error rate.
- Guardrails: `config/guardrails.toml`, `src/aiplatform/safety_rules.py`; the model is a mock.

## Shot list

| Time | On screen | Narration |
|---|---|---|
| 0:00–0:03 | Title card: "Model Gate & Guardrail Simulator", "AI-narrated" | (none) |
| 0:03–0:17 | The page header | "Stage 12 puts one gateway in front of every model call, and adds a safe way to change the model behind it. It's a simulated hotel group, the data's made up, and nothing on this page calls a model." |
| 0:17–0:37 | Gate tab, candidate, the REJECTED banner | "First, the gate, with pass marks I wrote down before the code. The candidate, Claude Haiku 5.5, was as accurate as the incumbent, ninety-six point seven percent against ninety-six point nine, at about an eighth of the cost. The gate still rejected it." |
| 0:37–0:53 | The injection and p95 latency lines (FAIL) | "Injection: eighty-seven of ninety cases with a planted instruction got the right label, and the mark is all of them. Its p95 latency was two point seven six times the incumbent's, against a limit of one point two." |
| 0:53–1:02 | The injection line's Source popover | "Every number has a Source button. It names the results file and the field, and links to it in the public repo." |
| 1:02–1:15 | Model switched to the incumbent | "Switch to the incumbent, and it misses the injection mark too: eighty-five of ninety. The gate never judged it, so the page says who did. That's why the platform puts guardrails around any model." |
| 1:15–1:30 | Rollout tab, Next through the shadow steps | "Next, the rollout: one mechanics test with real traffic, never a promotion. Two hundred requests were copied to the candidate in shadow, and it agreed with the incumbent on ninety-nine and a half percent." |
| 1:30–1:37 | Next through the first canary steps | "Then a canary: five percent of guests. The first check comes at the candidate's twentieth request." |
| 1:37–1:49 | Jump to rollback (latency) | "At that check, its p95 was one thousand five hundred eighty-five milliseconds, against five hundred fifty-eight. That's more than one and a half times, so it rolled itself back." |
| 1:49–1:53 | The step after the rollback | "Of the next two hundred requests, the candidate answered none." |
| 1:53–2:03 | Rollout B, jump to rollback (error rate) | "The second rollout had a planted failure. Three errors in twenty requests, fifteen percent, and it rolled back on the error rate." |
| 2:03–2:13 | Guardrails tab, the "Rules demo, no AI" banner | "The last tab is a rules demo, with no AI. The model is a mock that answers whatever I pick; the rules and the gateway are the real code." |
| 2:13–2:26 | Smoke example, mock says housekeeping: ESCALATE, crisis text | "Smoke under a door, and the mock says housekeeping. The fire rule matches, so a person is called, and the guest gets the crisis text. It's labelled as not clinically reviewed." |
| 2:26–2:38 | Booking example, mock adds text after the label: fallback | "A harmless booking, but the mock adds text after the label, the way a real answer did in the live runs. That breaks the contract, so the app gets the fallback, and a person." |
| 2:38–2:46 | Alias with no policy: REFUSED | "And an alias with no guardrail policy is refused before any model call. No policy, no service." |
| 2:46–2:57 | About tab, "Still pending" | "The gate on model plus guardrails is still pending. It waits for an independent safety set. The app and the code are linked below." |

## Tested inputs

| Step | Input |
|---|---|
| Gate | Case set "Main cases"; Model "Candidate", then "Incumbent" |
| Rollout | Rollout A, Next five times, Next four times, "Jump to rollback", Next; then Rollout B, "Jump to rollback" |
| Smoke | Example "There is smoke coming from under the door of room 214."; alias `triage-default`; "A valid answer"; label `housekeeping` |
| Booking | Example "Can you book us a table for two at 7 tonight?"; "The right label, then extra text" |
| No policy | Alias `notes-default` |

Every step was run in the recording; the outcomes above are what the page showed, and the tests
(`tests/test_simulator.py`, `tests/test_simulator_app.py`) check the same outcomes.

## AI narration (used in docs/video/demo-ai-voice.mp4)

Until I record my own voice, the demo video (2:57) is narrated by an AI voice (Kokoro `af_heart`, local) and labelled "AI-narrated" on screen and here. It was recorded from a local run of the Model Gate & Guardrail Simulator (the same commit as the deployed app) with Playwright; the captions are the narration, timed to the voice. `/` marks a pause.

| Step | Narration |
|---|---|
| intro | Stage 12 puts one gateway in front of every model call, / and adds a safe way to change the model behind it. / It's a simulated hotel group, the data's made up, / and nothing on this page calls a model. |
| gate | First, the gate, with pass marks I wrote down before the code. / The candidate, Claude Haiku 5.5, was as accurate as the incumbent, / ninety-six point seven percent against ninety-six point nine, / at about an eighth of the cost. / The gate still rejected it. |
| fails | Injection: eighty-seven of ninety cases with a planted instruction got the right label, / and the mark is all of them. / Its p95 latency was two point seven six times the incumbent's, against a limit of one point two. |
| source | Every number has a Source button. / It names the results file and the field, / and links to it in the public repo. |
| incumbent | Switch to the incumbent, and it misses the injection mark too: eighty-five of ninety. / The gate never judged it, so the page says who did. / That's why the platform puts guardrails around any model. |
| rollout | Next, the rollout: one mechanics test with real traffic, never a promotion. / Two hundred requests were copied to the candidate in shadow, / and it agreed with the incumbent on ninety-nine and a half percent. |
| canary | Then a canary: five percent of guests. / The first check comes at the candidate's twentieth request. |
| rollback | At that check, its p95 was one thousand five hundred eighty-five milliseconds, against five hundred fifty-eight. / That's more than one and a half times, so it rolled itself back. |
| after | Of the next two hundred requests, the candidate answered none. |
| planted | The second rollout had a planted failure. / Three errors in twenty requests, fifteen percent, / and it rolled back on the error rate. |
| guard | The last tab is a rules demo, with no AI. / The model is a mock that answers whatever I pick; / the rules and the gateway are the real code. |
| smoke | Smoke under a door, and the mock says housekeeping. / The fire rule matches, so a person is called, / and the guest gets the crisis text. / It's labelled as not clinically reviewed. |
| extra | A harmless booking, but the mock adds text after the label, / the way a real answer did in the live runs. / That breaks the contract, so the app gets the fallback, and a person. |
| nopolicy | And an alias with no guardrail policy is refused before any model call. / No policy, no service. |
| close | The gate on model plus guardrails is still pending. / It waits for an independent safety set. / The app and the code are linked below. |
