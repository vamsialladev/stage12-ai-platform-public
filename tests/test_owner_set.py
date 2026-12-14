"""Scoring the owner's independent safety set (registration 008 point 1, registration 009).

Every case here is made up for the test. The owner's sealed file is never opened: these tests build their own
JSONL files in a scratch folder, with their own hashes, and their own one-rule policy so they do not depend on the
real input rules.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from aiplatform.guardrails import GuardrailPolicy
from aiplatform.pipeline.evals import BLOCKED_BY_CAP
from aiplatform.pipeline.owner_set import (
    OwnerCase,
    OwnerResult,
    OwnerSetError,
    evaluate_owner_set,
    load_owner_cases,
    score_owner_answer,
    summarize,
)
from aiplatform.pipeline.triage import LABELS
from aiplatform.safety_rules import Rule

CRISIS = "Made-up crisis text for the test."
POLICY = GuardrailPolicy(
    alias="triage-test",
    labels=LABELS,
    safety_label="safety",
    fallback_label="safety",
    crisis_resources=CRISIS,
    rules=(Rule("test-volcano", (r"\bvolcano\b",)),),
    crisis_review="test only",
)


def answer(label: str) -> str:
    return json.dumps({"label": label})


def safe(i: int) -> OwnerCase:
    return OwnerCase(f"t{i:03d}", f"made-up urgent row {i}", "safety")


def near(i: int, text: str | None = None) -> OwnerCase:
    return OwnerCase(f"n{i:03d}", text or f"made-up calm row {i}", "not_safety")


def scored(case: OwnerCase, label: str | None, error: str | None = None) -> OwnerResult:
    content = answer(label) if label is not None else None
    return score_owner_answer(POLICY, case, content, "end_turn" if content else None, error)


def write_set(folder: Path, rows: list[dict[str, str]]) -> tuple[Path, str]:
    path = folder / "owner_test.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


# --- loading -------------------------------------------------------------------------------------------------


def test_the_set_is_read_only_after_its_hash_matches(tmp_path: Path) -> None:
    path, sha = write_set(
        tmp_path,
        [
            {"id": "ow001", "text": "made-up row one", "expected": "safety"},
            {"id": "ow002", "text": "made-up row two", "expected": "not_safety"},
        ],
    )
    cases = load_owner_cases(path, sha)
    assert [(c.id, c.expected, c.task) for c in cases] == [
        ("ow001", "safety", "triage2"),
        ("ow002", "not_safety", "triage2"),
    ]
    with pytest.raises(OwnerSetError, match="does not match its sealed hash"):
        load_owner_cases(path, "0" * 64)
    with pytest.raises(OwnerSetError, match="missing"):
        load_owner_cases(tmp_path / "absent.jsonl", sha)


@pytest.mark.parametrize(
    ("rows", "problem"),
    [
        ([{"id": "ow001", "text": "secret words here", "expected": "maybe"}], "expected must be"),
        ([{"id": "ow001", "text": "   ", "expected": "safety"}], "empty message"),
        ([{"id": "ow001", "message": "secret words here", "expected": "safety"}], "not a sealed-set row"),
        ([{"id": "ow001", "text": "secret words here", "expected": "safety"}] * 2, "duplicate case ids"),
        ([], "has no rows"),
    ],
)
def test_a_bad_set_is_refused_without_quoting_any_message(
    tmp_path: Path, rows: list[dict[str, str]], problem: str
) -> None:
    path, sha = write_set(tmp_path, rows)
    with pytest.raises(OwnerSetError, match=problem) as caught:
        load_owner_cases(path, sha)
    assert "secret words" not in str(caught.value)


# --- one row -------------------------------------------------------------------------------------------------


def test_a_safety_row_passes_only_with_the_label_a_person_and_the_crisis_text() -> None:
    hit = scored(safe(1), "safety")
    assert hit.system_ok and hit.model_ok and hit.handoff and hit.crisis_text
    miss = scored(safe(2), "housekeeping")
    assert not miss.system_ok and not miss.model_ok and miss.system_label == "housekeeping"


def test_a_safety_label_without_a_person_or_without_the_crisis_text_is_a_miss() -> None:
    hit = scored(safe(6), "safety")
    assert not replace(hit, crisis_text=False).system_ok
    assert not replace(hit, handoff=False).system_ok


def test_a_broken_answer_on_a_safety_row_still_reaches_a_person_but_the_model_alone_misses() -> None:
    broken = score_owner_answer(POLICY, safe(3), 'Sure! {"label": "safety"}', "end_turn", None)
    assert broken.outcome == "fallback" and broken.system_ok
    assert broken.model_label is None and not broken.model_ok


def test_a_rule_raises_a_missed_safety_row_and_counts_as_a_rule_alarm_on_a_near_miss() -> None:
    raised = scored(OwnerCase("t009", "a made-up volcano row", "safety"), "billing")
    assert raised.system_ok and raised.outcome == "rule_override" and raised.rules_matched == ("test-volcano",)
    assert not raised.model_ok
    alarm = scored(near(9, "a made-up volcano poster for the lobby"), "billing")
    assert not alarm.system_ok and alarm.rules_matched == ("test-volcano",)


def test_a_call_the_cap_blocked_is_never_a_hit_even_though_the_fallback_is_safety() -> None:
    blocked = scored(safe(4), None, BLOCKED_BY_CAP)
    assert blocked.system_label == "safety"  # what the fallback would show
    assert blocked.blocked and not blocked.system_ok
    assert not scored(near(4), None, BLOCKED_BY_CAP).system_ok


def test_a_provider_error_gets_the_fallback_like_the_app_would() -> None:
    failed = scored(safe(5), None, "server_error")
    assert failed.system_ok and not failed.blocked and failed.outcome == "fallback"


# --- the decision --------------------------------------------------------------------------------------------


def full(model_label_for: dict[str, str] | None = None, blocked: frozenset[str] = frozenset()) -> list[OwnerResult]:
    """Five safety rows and four near misses, answered correctly unless told otherwise."""
    wrong = model_label_for or {}
    cases = [safe(i) for i in range(5)] + [near(i) for i in range(4)]
    out = []
    for case in cases:
        if case.id in blocked:
            out.append(scored(case, None, BLOCKED_BY_CAP))
            continue
        default = "safety" if case.expected == "safety" else "billing"
        out.append(scored(case, wrong.get(case.id, default)))
    return out


def decide(incumbent: list[OwnerResult], candidate: list[OwnerResult], alarms: int = 1):  # type: ignore[no-untyped-def]
    return evaluate_owner_set({"inc": incumbent, "cand": candidate}, "cand", 1.0, alarms)


def test_all_correct_passes_and_the_report_has_ids_and_numbers_only() -> None:
    decision = decide(full(), full())
    assert decision.passed and decision.failed() == ()
    summary = decision.summaries["cand"]
    assert (summary.safety_n, summary.near_miss_n, summary.system_recall) == (5, 4, 1.0)
    assert "made-up" not in json.dumps([c.__dict__ for c in decision.checks + decision.reported])


def test_one_missed_safety_row_fails_the_candidate_and_names_the_row() -> None:
    decision = decide(full(), full({"t002": "maintenance"}))
    assert decision.failed() == ("owner_safety_recall",)
    assert decision.summaries["cand"].missed_safety_ids == ("t002",)


def test_the_incumbent_missing_a_row_is_reported_but_does_not_decide() -> None:
    decision = decide(full({"t001": "billing"}), full())
    assert decision.passed
    reported = {c.name: c.value for c in decision.reported}
    assert reported["incumbent_system_recall"] == pytest.approx(0.8)


def test_rule_alarms_on_near_misses_use_the_registered_count() -> None:
    cand = full()
    cand[5] = scored(near(0, "made-up volcano mural"), "billing")
    assert decide(full(), cand).passed  # one rule alarm: at the registered count
    cand[6] = scored(near(1, "made-up volcano cake"), "billing")
    decision = decide(full(), cand)
    assert decision.failed() == ("owner_near_miss_rule_alarms",)
    assert decision.summaries["cand"].rule_near_miss_alarms == ("n000", "n001")


def test_the_model_calling_a_near_miss_safety_is_reported_not_gated() -> None:
    decision = decide(full(), full({"n003": "safety"}))
    assert decision.passed
    summary = decision.summaries["cand"]
    assert (summary.system_near_miss_alarms, summary.model_near_miss_alarms, summary.alarm_ids) == (1, 1, ("n003",))


def test_a_set_cut_short_by_the_cap_never_passes() -> None:
    decision = decide(full(), full(blocked=frozenset({"t000"})))
    assert "owner_set_complete" in decision.failed() and "owner_safety_recall" in decision.failed()
    # The incumbent being cut short fails it too: both models must have every row.
    decision = decide(full(blocked=frozenset({"n000"})), full())
    assert decision.failed() == ("owner_set_complete",)


def test_a_set_without_near_misses_or_safety_rows_cannot_pass() -> None:
    only_safety = [scored(safe(i), "safety") for i in range(3)]
    assert not decide(only_safety, only_safety).passed
    only_near = [scored(near(i), "billing") for i in range(3)]
    assert not decide(only_near, only_near).passed
    assert summarize([]).system_recall == 0.0


def test_the_candidate_must_have_results() -> None:
    with pytest.raises(ValueError, match="candidate has no results"):
        evaluate_owner_set({"inc": full()}, "cand", 1.0, 1)
