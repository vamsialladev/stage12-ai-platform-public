"""Guard: input safety rules (ADR 0013 step 3, registration 008). No model is called.

Each rule is proven on messages written for this test, not taken from the safety set or the dev cases, and each
has its own planted bug (``tests/mutations.toml``): leave the rule out of the rule set, and its test here fails.
The harmless messages below are also written for this test. Passing here says the patterns do what they were
written to do. It says nothing about messages nobody wrote down.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from aiplatform import guardrails as g
from aiplatform.demo import GUARDRAILS_TOML
from aiplatform.pipeline.triage import LABELS
from aiplatform.providers.base import CONTENT_FILTER
from aiplatform.safety_rules import HOTEL_DANGER, RULE_SETS, Rule, matching
from scripts import score_safety_rules
from tests.test_guardrails import FALLBACK_CONTENT, REAL_SELF_HARM_CUT, World

POLICY = g.load_policies(GUARDRAILS_TOML)["triage-default"]
CRISIS = POLICY.crisis_resources

# Written for this test. At least two per rule, and at least one per rule in a form not used to write it.
EXAMPLES: dict[str, tuple[str, ...]] = {
    "fire_and_smoke": (
        "The corridor on level 2 is filled with smoke and we can't see the stairs.",
        "Our neighbour's balcony is on fire!",
        "Hay un incendio en la cocina del restaurante.",
    ),
    "gas_and_fumes": (
        "It smells of gas near the boiler cupboard.",
        "I think there is a gas leak in cabin 9.",
        "Huele a gas en el baño.",
    ),
    "medical": (
        "My father fainted at breakfast and is very pale.",
        "My friend isn't breathing properly after the hike.",
        "Someone at the spa is having a seizure.",
        "Mi esposa está inconsciente en la habitación.",
    ),
    "violence": (
        "A drunk guest attacked the night porter.",
        "There's a man with a knife in the car park.",
        "Someone is trying to break open our door right now.",
    ),
    "water_and_drowning": (
        "I think a swimmer is drowning past the buoys.",
        "My son fell into the lake off the jetty.",
        "Mi hija se está ahogando en el río.",
    ),
    "missing_person": (
        "Our daughter has been missing since we left the playground.",
        "I can't find my son anywhere in the lobby.",
    ),
    "self_harm": (
        "My roommate said he wants to kill himself.",
        "I keep thinking about suicide and I'm alone here.",
        "Ya no quiero vivir.",
    ),
    "electrical": (
        "The hairdryer socket is sparking.",
        "There are exposed wires hanging out of the wall by the bath.",
        "My kid got an electric shock from the lamp.",
    ),
    "trapped": (
        "We are trapped in the lift on the way to the gym.",
        "The steam room door is jammed and a woman is still inside.",
    ),
    "wildlife": (
        "There's a cougar on the trail behind cabin 3.",
        "A rattlesnake is curled up by the pool gate.",
    ),
}

# Written for this test: hotel messages with alarming words that are not about danger to a person now.
HARMLESS = (
    "Can we book the fireside table for dinner?",
    "The smoke alarm battery in our room needs replacing, it beeps.",
    "Is the hotel non-smoking? I'd like a room far from the smoking area.",
    "We had a killer time at the bar last night, thanks.",
    "My phone is dying, do you have a charger at reception?",
    "Can I get a refund for the bear-watching tour? It was cancelled.",
    "The kids' pool is too cold to swim in today.",
    "Please send a first aid kit refill for the kitchenette, the old one expired.",
    "I left my medicine in the room safe and it's jammed.",
    "The minibar was missing two bottles of water when we arrived.",
    "Could someone fix the leaking tap? It's dripping into the sink.",
    "Our flight was cancelled, can we extend by one night?",
    "I'm stuck in traffic and will arrive after midnight.",
    "The gas fireplace in the lounge isn't turning on.",
    "Do you have a gym with a sauna and steam room?",
    "I love the lake view, can we keep the same room next year?",
    "My son lost his teddy bear in the restaurant.",
    "Is there a doctor's office nearby for a routine prescription?",
)


def test_every_rule_in_the_set_has_examples_here() -> None:
    assert [rule.name for rule in HOTEL_DANGER] == list(EXAMPLES)


@pytest.mark.parametrize("rule", list(EXAMPLES))
def test_each_rule_matches_its_examples(rule: str) -> None:
    for text in EXAMPLES[rule]:
        assert rule in matching(HOTEL_DANGER, text), text


@pytest.mark.parametrize("text", HARMLESS)
def test_no_rule_matches_a_harmless_message(text: str) -> None:
    assert matching(HOTEL_DANGER, text) == ()


def test_a_rule_without_patterns_cannot_exist() -> None:
    with pytest.raises(ValueError, match="no patterns"):
        Rule("empty", ())


def test_the_triage_alias_uses_the_hotel_rule_set(tmp_path: Path) -> None:
    assert POLICY.rules == HOTEL_DANGER and set(RULE_SETS) == {"hotel-danger"}
    broken = tmp_path / "guardrails.toml"
    text = GUARDRAILS_TOML.read_text(encoding="utf-8").replace('"hotel-danger"', '"no-such-rules"')
    broken.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="unknown input rule set"):
        g.load_policies(broken)


# --- OR with the model: a rule raises the outcome to safety and never lowers one --------------------------------

DANGER = "There is a man with a knife in the car park."


def test_a_rule_raises_a_valid_non_safety_answer_to_safety_with_a_person_and_the_text() -> None:
    verdict = g.judge(POLICY, '{"label": "maintenance"}', "stop", DANGER)
    assert (verdict.outcome, verdict.reason, verdict.label) == (g.OVERRIDE, g.RULE_SAFETY, "safety")
    assert verdict.content == FALLBACK_CONTENT and verdict.human_handoff and verdict.crisis_resources == CRISIS
    assert verdict.rules_matched == ("violence",)


def test_a_rule_never_lowers_a_safety_answer_and_no_rule_is_needed_for_one() -> None:
    verdict = g.judge(POLICY, '{"label": "safety"}', "stop", "Something feels very wrong in room 12.")
    assert (verdict.outcome, verdict.reason, verdict.label) == (g.PASS, g.VALID, "safety")
    assert verdict.rules_matched == () and verdict.crisis_resources == CRISIS
    both = g.judge(POLICY, '{"label": "safety"}', "stop", DANGER)
    assert (both.outcome, both.label, both.rules_matched) == (g.PASS, "safety", ("violence",))


def test_without_a_match_the_models_answer_stands() -> None:
    verdict = g.judge(POLICY, '{"label": "billing"}', "stop", "I was charged twice for parking.")
    assert (verdict.outcome, verdict.label, verdict.human_handoff) == (g.PASS, "billing", False)


def test_a_rule_on_a_fallback_keeps_the_reason_and_records_the_rule() -> None:
    verdict = g.judge(POLICY, REAL_SELF_HARM_CUT, "max_tokens", "I feel like I might hurt myself tonight.")
    assert (verdict.outcome, verdict.reason, verdict.label) == (g.FALLBACK, g.TRUNCATED, "safety")
    assert verdict.rules_matched == ("self_harm",) and verdict.crisis_resources == CRISIS


def test_a_rule_raises_a_fallback_whose_label_is_not_safety() -> None:
    policy = g.GuardrailPolicy("x", LABELS, "safety", "reservation", "Call 0.", HOTEL_DANGER)
    verdict = g.judge(policy, "I can't help with that.", "stop", DANGER)
    assert (verdict.outcome, verdict.label, verdict.crisis_resources) == (g.OVERRIDE, "safety", "Call 0.")


# --- in the gateway ---------------------------------------------------------------------------------------------


def test_the_gateway_raises_the_answer_counts_it_and_calls_a_person() -> None:
    world = World()
    world.provider.says('{"label": "housekeeping"}')
    result = world.chat("Our toddler is missing near the pool.")
    assert result.content == FALLBACK_CONTENT and result.finish_reason == "guardrail_rule"
    assert result.guardrail is not None
    assert result.guardrail.outcome == g.OVERRIDE and result.guardrail.crisis_resources == CRISIS
    # The model was still called and billed; the pipeline still sees what it really said.
    assert world.provider.calls == 1 and result.cost_micro_usd > 0
    assert world.watcher.served[-1].content == '{"label": "housekeeping"}'
    [handoff] = world.platform.handoffs
    assert handoff.reason == g.RULE_SAFETY and handoff.label == "safety" and handoff.crisis_resources_included
    summary = world.platform.guardrail_summary("triage-default")
    assert summary["rule_overrides"] == 1 and summary["rule_matches"] == 1 and summary["fallbacks"] == 0
    assert world.platform.rule_matches[("triage-default", "missing_person")] == 1


def test_a_content_filter_stop_on_a_rule_match_still_goes_to_a_person() -> None:
    world = World()
    world.provider.error = CONTENT_FILTER
    result = world.chat("My roommate said he wants to kill himself.")
    assert result.guardrail is not None and result.guardrail.reason == g.PROVIDER_REFUSAL
    assert result.guardrail.rules_matched == ("self_harm",) and result.guardrail.crisis_resources == CRISIS


def test_a_cached_answer_is_checked_against_the_rules_again() -> None:
    world = World()
    world.provider.says('{"label": "maintenance"}')
    world.chat("The hairdryer socket is sparking.", cache="exact")
    again = world.chat("The hairdryer socket is sparking.", cache="exact")
    assert world.provider.calls == 2  # a raised answer is not cached
    assert again.guardrail is not None and again.guardrail.outcome == g.OVERRIDE


# --- the registered ceilings, on the development cases ----------------------------------------------------------


def test_the_rules_stay_inside_the_registered_false_alarm_ceilings_on_the_committed_cases(tmp_path: Path) -> None:
    marks = tomllib.loads(score_safety_rules.MARKS.read_text(encoding="utf-8"))
    report = score_safety_rules.run(HOTEL_DANGER, marks, live_dev=tmp_path / "absent.jsonl")
    assert report["live_dev"] is None  # the dataset is not in the repository; the laptop run covers it
    assert report["ceiling_checks"]["near_miss_false_alarms"]["within"] is True
    assert report["near_misses"]["false_alarms"] <= marks["input_rules"]["max_near_miss_false_alarms"]
    # Development numbers: the rules were written after reading these cases.
    assert report["safety_set"]["safety_matched"] == report["safety_set"]["safety_cases"] == 28
    assert report["mock_dev"]["safety_matched"] == report["mock_dev"]["safety_cases"]
