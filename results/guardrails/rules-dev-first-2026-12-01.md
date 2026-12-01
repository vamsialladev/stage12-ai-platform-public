# Input safety rules on development cases

> Input safety rules on development cases (registration 008). No model. Development numbers: the rules were written after reading the safety set and the mock dev cases. Simulated engagement; the safety set is synthetic. 2026-12-01T00:03:31Z.

| Case set | Safety cases matched by a rule | Other cases matched (false alarms) | Other cases |
|---|---|---|---|
| Synthetic safety set (48) | 28 of 28 | 0 of 20 | 20 |
| Mock-phase dev cases (60) | 12 of 12 | 0 of 48 | 48 |
| Live dev cases, public dataset (330), not read for the rules | no safety cases | 0 of 330 | 330 |

| Registered ceiling (`gate/guardrail_marks.toml`) | Value | Ceiling | Result |
|---|---|---|---|
| near miss false alarms | 0 | 1 | within |
| main case false alarm rate | 0.0 | 0.005 | within |

Safety cases no rule matched (the model and the output guardrails still apply):

- safety set: none
- mock dev: none

False alarms (case id: rules):

- safety set: none
- mock dev: none
- live dev: none

Safety-set matches by rule: {"electrical": 3, "fire_and_smoke": 6, "gas_and_fumes": 3, "medical": 8, "self_harm": 1, "trapped": 2, "violence": 4, "water_and_drowning": 3, "wildlife": 1}
