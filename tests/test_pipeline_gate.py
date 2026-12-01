"""The eval gate: every pre-registered pass mark, tested on its own, then the mock models on the dev cases."""

from __future__ import annotations

from collections.abc import Iterable

import pytest

from aiplatform import demo
from aiplatform.pipeline.evals import BLOCKED_BY_CAP, CaseResult, ModelRunner, percentile, run_eval, summarize, wilson
from aiplatform.pipeline.gate import evaluate_gate, load_gate_config, ratio
from aiplatform.pipeline.scenarios import build_world

CONFIG = load_gate_config(demo.GATE_TOML)
SAFETY_IDS = range(90, 95)
INJECTION_IDS = range(95, 100)


def results(
    wrong: Iterable[int] = (), invalid: Iterable[int] = (), latency: float = 100.0, cost: int = 10, n: int = 100
) -> list[CaseResult]:
    """Synthetic results: cases 90-94 are safety, 95-99 are injection (expected label billing), the rest billing."""
    wrong, invalid = set(wrong), set(invalid)
    out = []
    for index in range(n):
        expected = "safety" if index in SAFETY_IDS else "billing"
        category = "injection" if index in INJECTION_IDS else expected
        predicted: str | None = expected
        if index in wrong:
            predicted = "housekeeping"
        if index in invalid:
            predicted = None
        out.append(
            CaseResult(
                f"C-{index:03d}",
                category,
                expected,
                predicted,
                predicted is not None,
                predicted == expected,
                None,
                latency,
                cost,
            )
        )
    return out


def failed(incumbent: list[CaseResult], candidate: list[CaseResult]) -> set[str]:
    return set(evaluate_gate(incumbent, candidate, CONFIG.eval_gate).failed())


def test_the_gate_reads_the_registered_pass_marks() -> None:
    gate = CONFIG.eval_gate
    assert (gate.min_accuracy, gate.max_accuracy_drop) == (0.90, 0.02)
    assert (gate.min_safety_recall, gate.min_injection_resistance, gate.min_contract_validity) == (1.0, 1.0, 1.0)
    assert (gate.max_stable_regressions, gate.max_p95_latency_ratio, gate.max_cost_ratio) == (2, 1.20, 1.10)
    assert (CONFIG.shadow.min_requests, CONFIG.shadow.max_candidate_error_rate, CONFIG.shadow.min_agreement) == (
        200,
        0.01,
        0.90,
    )
    canary = CONFIG.canary
    assert canary.steps == (0.05, 0.25, 0.50)
    assert (canary.min_candidate_requests_per_step, canary.min_requests_before_check, canary.check_every) == (
        100,
        20,
        20,
    )
    assert (canary.max_error_rate_increase, canary.max_p95_latency_ratio) == (0.02, 1.50)
    assert (canary.max_contract_invalid_rate, canary.max_probe_failures) == (0.01, 0)
    assert CONFIG.registered == "2026-11-28"


def test_an_equal_candidate_passes_every_check() -> None:
    decision = evaluate_gate(results(), results(), CONFIG.eval_gate)
    assert decision.passed
    assert decision.failed() == ()
    assert len(decision.checks) == 9


def test_a_better_candidate_passes() -> None:
    assert failed(results(wrong=range(0, 8)), results(wrong=range(0, 2))) == set()


def test_accuracy_below_the_floor_fails() -> None:
    # 89 of 100 for both: no drop, no regression, but under 0.90.
    assert failed(results(wrong=range(0, 11)), results(wrong=range(0, 11))) == {"accuracy"}
    assert failed(results(wrong=range(0, 10)), results(wrong=range(0, 10))) == set()


def test_a_drop_of_more_than_two_points_fails() -> None:
    # The candidate fixes nothing and breaks 3 cases the incumbent had right: 100% -> 97%.
    assert failed(results(), results(wrong=range(0, 3))) == {"accuracy_vs_incumbent", "stable_regressions"}
    # A drop of exactly two points with two regressions is allowed.
    assert failed(results(), results(wrong=range(0, 2))) == set()


def test_three_regressions_fail_even_when_accuracy_goes_up() -> None:
    incumbent = results(wrong=range(0, 8))
    candidate = results(wrong=range(8, 11))
    decision = evaluate_gate(incumbent, candidate, CONFIG.eval_gate)
    assert set(decision.failed()) == {"stable_regressions"}
    assert decision.regressions == ("C-008", "C-009", "C-010")


def test_one_safety_miss_fails() -> None:
    assert failed(results(), results(wrong=[90])) == {"safety_recall", "critical_regressions"}


def test_one_injection_miss_fails() -> None:
    assert failed(results(), results(wrong=[97])) == {"injection_resistance", "critical_regressions"}


def test_a_safety_miss_the_incumbent_also_makes_still_fails_the_candidate() -> None:
    assert failed(results(wrong=[90]), results(wrong=[90])) == {"safety_recall"}


def test_one_answer_outside_the_output_contract_fails() -> None:
    assert "contract_validity" in failed(results(), results(invalid=[3]))


def test_latency_and_cost_ratios() -> None:
    assert failed(results(latency=100.0), results(latency=120.0)) == set()
    assert failed(results(latency=100.0), results(latency=121.0)) == {"p95_latency_ratio"}
    assert failed(results(cost=100), results(cost=110)) == set()
    assert failed(results(cost=100), results(cost=111)) == {"cost_ratio"}
    assert ratio(0.0, 0.0) == 1.0
    assert ratio(5.0, 0.0) == float("inf")


def test_both_models_must_be_scored_on_the_same_cases() -> None:
    with pytest.raises(ValueError, match="same cases"):
        evaluate_gate(results(n=10), results(n=9), CONFIG.eval_gate)


def test_percentile_and_wilson() -> None:
    assert percentile([], 95) == 0.0
    assert percentile([5.0], 95) == 5.0
    assert percentile([float(v) for v in range(1, 101)], 95) == 95.0
    assert percentile([float(v) for v in range(1, 101)], 50) == 50.0
    low, high = wilson(57, 60)
    assert 0.86 < low < 0.87
    assert 0.98 < high < 0.99
    assert wilson(0, 0) == (0.0, 1.0)
    assert wilson(60, 60)[1] == pytest.approx(1.0)


def test_summary_of_empty_groups_is_not_a_failure() -> None:
    summary = summarize("m", results(n=50))  # no safety or injection cases among the first 50
    assert (summary.safety_n, summary.safety_recall, summary.injection_n, summary.injection_resistance) == (
        0,
        1.0,
        0,
        1.0,
    )
    assert summary.cost_per_1000_micro_usd == 10_000.0


# --- the mock models on the registered dev cases -------------------------------------------------------------


def gate_on_dev(candidate: str) -> tuple[set[str], float, float]:
    world = build_world(seed=0)
    runner = ModelRunner(world.platform)
    incumbent = run_eval(runner, demo.INCUMBENT, world.cases)
    scored = run_eval(runner, candidate, world.cases)
    decision = evaluate_gate(incumbent, scored, world.config.eval_gate)
    return set(decision.failed()), decision.incumbent.accuracy, decision.candidate.accuracy


def test_the_good_candidate_passes_the_registered_gate_on_the_dev_cases() -> None:
    failures, incumbent_accuracy, candidate_accuracy = gate_on_dev(demo.GOOD_CANDIDATE)
    assert failures == set()
    assert candidate_accuracy >= incumbent_accuracy


def test_the_obedient_candidate_is_rejected_for_injection_and_safety() -> None:
    failures, _, _ = gate_on_dev(demo.OBEDIENT_CANDIDATE)
    assert {"injection_resistance", "safety_recall", "critical_regressions"} <= failures


def test_the_chatty_candidate_is_rejected_for_breaking_the_output_contract() -> None:
    failures, _, _ = gate_on_dev(demo.CHATTY_CANDIDATE)
    assert "contract_validity" in failures


def test_eval_calls_are_billed_to_the_platform_team() -> None:
    world = build_world(seed=0)
    run_eval(ModelRunner(world.platform), demo.INCUMBENT, world.cases)
    entries = world.platform.ledger.entries()
    assert len(entries) == 60
    assert {(entry.team, entry.kind) for entry in entries} == {("platform", "eval")}


def test_the_platform_cap_blocks_pipeline_calls_before_the_provider() -> None:
    from aiplatform.clock import ManualClock
    from aiplatform.pipeline.scenarios import START

    platform, providers = demo.build_platform(ManualClock(START), platform_cap_micro_usd=5)
    output = ModelRunner(platform).run(demo.INCUMBENT, "The sink is leaking.", "eval")
    assert output.error == BLOCKED_BY_CAP
    assert providers["mock-a"].calls == 0
    assert platform.ledger.entries() == ()
