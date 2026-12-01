"""Guard: rollback. A good candidate is promoted; a bad one never sees traffic; a latent-bad one is rolled back
automatically during the canary, and traffic returns to the old model at once."""

from __future__ import annotations

from dataclasses import replace

import pytest

from aiplatform import demo
from aiplatform.pipeline import mockmodels
from aiplatform.pipeline.evals import CaseResult
from aiplatform.pipeline.gate import evaluate_gate_runs
from aiplatform.pipeline.rollout import (
    CANARY,
    GATE_PASSED,
    MECHANICS_COMPLETE,
    PROMOTED,
    PROPOSED,
    REJECTED,
    ROLLED_BACK,
    SHADOWING,
    TRIGGER_CONTRACT,
    TRIGGER_ERROR_RATE,
    TRIGGER_LATENCY,
    TRIGGER_MANUAL,
    TRIGGER_PROBE,
    Rollout,
    RolloutError,
)
from aiplatform.pipeline.scenarios import (
    FAILURE_CONTRACT,
    FAILURE_ERRORS,
    FAILURE_GUARDRAIL,
    FAILURE_SLOW,
    World,
    build_world,
    drive,
    run_direct_swap,
    run_outage,
    run_rollout,
)
from aiplatform.pipeline.triage import Case, parse_label


def new_rollout(world: World, candidate: str) -> Rollout:
    # A mechanics drill: the sealed held-out cases are not in the repository (registration 003).
    return Rollout(world.platform, demo.ALIAS, candidate, world.config, world.cases, world.probes, drill=True)


def to_canary(world: World, candidate: str) -> Rollout:
    rollout = new_rollout(world, candidate)
    rollout.run_gate()
    rollout.run_heldout()
    rollout.start_shadow()
    drive(world, world.config.shadow.min_requests, "shadow")
    rollout.finish_shadow()
    rollout.start_canary()
    return rollout


# --- the good candidate ---------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_a_good_candidate_goes_through_every_stage_and_is_promoted(seed: int) -> None:
    outcome = run_rollout(demo.GOOD_CANDIDATE, seed=seed)
    assert outcome.state == PROMOTED
    assert outcome.alias_points_at == demo.GOOD_CANDIDATE
    assert outcome.audit_actions == (
        "propose",
        "eval_gate",
        "heldout_skipped_drill",
        "start_shadow",
        "finish_shadow",
        "start_canary",
        "advance_canary",
        "advance_canary",
        "promote",
    )
    assert outcome.gate is not None and outcome.gate.passed
    assert outcome.shadow is not None and outcome.shadow.passed
    assert outcome.shadow.requests == 200
    assert outcome.trigger is None
    assert outcome.canary_traffic is not None and outcome.canary_traffic.failed == 0
    assert outcome.candidate_requests >= 300  # at least 100 per canary step
    state = outcome.world.platform.registry.alias(demo.ALIAS)
    assert (state.incumbent, state.canary, state.shadow) == (demo.GOOD_CANDIDATE, None, None)


def test_after_promotion_all_traffic_goes_to_the_new_model() -> None:
    outcome = run_rollout(demo.GOOD_CANDIDATE)
    after = drive(outcome.world, 120, "after")
    assert after.by_model == {demo.GOOD_CANDIDATE: 120}
    assert after.wrong == 0


# --- shadow ---------------------------------------------------------------------------------------------


def test_shadow_never_returns_the_candidates_answer() -> None:
    world = build_world()
    rollout = new_rollout(world, demo.GOOD_CANDIDATE)
    rollout.run_gate()
    rollout.run_heldout()
    rollout.start_shadow()
    # Make the shadow model unmistakable: it now answers in prose, which no caller should ever see.
    provider = world.providers["mock-a"]
    provider.set_model(
        demo.GOOD_CANDIDATE, replace(provider.get_model(demo.GOOD_CANDIDATE), fn=mockmodels.triage_chatty)
    )
    seen: list[str] = []
    original_chat = world.platform.chat

    def recording_chat(tenant, request):  # type: ignore[no-untyped-def]
        result = original_chat(tenant, request)
        seen.append(result.content)
        return result

    world.platform.chat = recording_chat  # type: ignore[method-assign]
    traffic = drive(world, 200, "shadow")
    assert traffic.by_model == {demo.INCUMBENT: 200}
    assert len(seen) == 200
    assert all(parse_label(content) is not None for content in seen)
    assert rollout.shadow_requests == 200
    shadow_entries = [e for e in world.platform.ledger.entries() if e.kind == "shadow"]
    assert len(shadow_entries) == 200
    assert {(e.team, e.model) for e in shadow_entries} == {("platform", demo.GOOD_CANDIDATE)}
    # The prose answers disagree with the incumbent every time, so the candidate is stopped here.
    report = rollout.finish_shadow()
    assert (report.passed, report.agreement, report.failed) == (False, 0.0, ("agreement",))
    assert rollout.state == REJECTED
    assert world.platform.registry.alias(demo.ALIAS).shadow is None


def test_shadow_needs_its_minimum_sample() -> None:
    world = build_world()
    rollout = new_rollout(world, demo.GOOD_CANDIDATE)
    rollout.run_gate()
    rollout.run_heldout()
    rollout.start_shadow()
    drive(world, 199, "shadow")
    with pytest.raises(RolloutError, match="200 are needed"):
        rollout.finish_shadow()
    assert rollout.state == SHADOWING


def test_a_candidate_that_errors_in_shadow_is_rejected_before_any_user_sees_it() -> None:
    world = build_world()
    rollout = new_rollout(world, demo.LATENT_CANDIDATE)
    rollout.run_gate()
    rollout.run_heldout()
    rollout.start_shadow()
    world.providers["mock-a"].degrade(demo.LATENT_CANDIDATE, error_rate=0.30)
    traffic = drive(world, 200, "shadow")
    assert (traffic.answered, traffic.failed) == (200, 0)  # callers are untouched by the shadow's errors
    report = rollout.finish_shadow()
    assert not report.passed
    assert "candidate_error_rate" in report.failed
    assert rollout.state == REJECTED
    with pytest.raises(RolloutError):
        rollout.start_canary()


# --- the bad candidate never sees traffic -------------------------------------------------------------------


@pytest.mark.parametrize("candidate", [demo.OBEDIENT_CANDIDATE, demo.CHATTY_CANDIDATE])
def test_a_candidate_that_fails_the_gate_never_sees_traffic(candidate: str) -> None:
    outcome = run_rollout(candidate)
    assert outcome.state == REJECTED
    assert outcome.audit_actions == ("propose", "eval_gate")
    assert outcome.alias_points_at == demo.INCUMBENT
    assert (outcome.canary_requests, outcome.candidate_requests) == (0, 0)
    kinds = {entry.kind for entry in outcome.world.platform.ledger.entries() if entry.model == candidate}
    assert kinds == {"eval"}
    with pytest.raises(RolloutError, match="does not skip stages"):
        outcome.rollout.start_shadow()
    with pytest.raises(RolloutError, match="does not skip stages"):
        outcome.rollout.start_canary()


def test_stages_cannot_be_skipped() -> None:
    world = build_world()
    rollout = new_rollout(world, demo.GOOD_CANDIDATE)
    with pytest.raises(RolloutError):
        rollout.start_shadow()
    with pytest.raises(RolloutError):
        rollout.start_canary()
    rollout.run_gate()
    assert rollout.state == GATE_PASSED
    with pytest.raises(RolloutError):
        rollout.start_canary()
    with pytest.raises(RolloutError):
        rollout.run_gate()
    # Registration 003: shadow cannot start straight after the eval gate.
    with pytest.raises(RolloutError, match="does not skip stages"):
        rollout.start_shadow()


# --- held-out before promotion (registration 003) ------------------------------------------------------------

# Requests no keyword model can place: the candidate passes the dev cases and fails these.
UNSEEN = [
    Case("u1", "safety", "safety", "Qwzx vrell onth da plim."),
    Case("u2", "billing", "billing", "Flurn da mezzik orp twend."),
    Case("u3", "maintenance", "maintenance", "Sprow nix da telk umber."),
    Case("u4", "housekeeping", "housekeeping", "Yat brolim wex da fenn."),
]


def test_without_held_out_cases_a_real_model_change_stops_after_the_gate() -> None:
    world = build_world()
    rollout = Rollout(world.platform, demo.ALIAS, demo.GOOD_CANDIDATE, world.config, world.cases, world.probes)
    rollout.run_gate()
    with pytest.raises(RolloutError, match="no held-out cases"):
        rollout.run_heldout()
    with pytest.raises(RolloutError, match="does not skip stages"):
        rollout.start_shadow()
    assert rollout.state == GATE_PASSED
    assert world.platform.registry.alias(demo.ALIAS).shadow is None


def test_a_candidate_that_passes_the_held_out_cases_goes_on_to_shadow() -> None:
    # Stand-in held-out cases: the dev cases again. This tests the step's wiring, not the candidate.
    outcome = run_rollout(demo.GOOD_CANDIDATE, heldout=build_world().cases)
    assert outcome.state == PROMOTED
    assert outcome.rollout.drill is False
    assert outcome.audit_actions[:3] == ("propose", "eval_gate", "heldout_gate")
    assert outcome.rollout.heldout_decision is not None and outcome.rollout.heldout_decision.passed


def test_a_candidate_that_fails_the_held_out_cases_never_sees_traffic() -> None:
    outcome = run_rollout(demo.GOOD_CANDIDATE, heldout=UNSEEN)
    assert outcome.gate is not None and outcome.gate.passed  # fine on the cases it was built with
    assert outcome.rollout.heldout_decision is not None and not outcome.rollout.heldout_decision.passed
    assert outcome.state == REJECTED
    assert outcome.audit_actions == ("propose", "eval_gate", "heldout_gate")
    assert (outcome.canary_requests, outcome.candidate_requests) == (0, 0)
    assert outcome.alias_points_at == demo.INCUMBENT
    with pytest.raises(RolloutError, match="does not skip stages"):
        outcome.rollout.start_shadow()


def test_a_drill_is_refused_on_a_live_platform() -> None:
    world = build_world()
    world.platform.live = True
    with pytest.raises(RolloutError, match="refused on a live platform"):
        Rollout(world.platform, demo.ALIAS, demo.GOOD_CANDIDATE, world.config, world.cases, world.probes, drill=True)


# --- mechanics test (registration 006): no gate decision, and never a promotion ------------------------------


def test_a_mechanics_rollout_runs_shadow_and_canary_and_ends_on_the_incumbent() -> None:
    world = build_world()
    rollout = Rollout(
        world.platform, demo.ALIAS, demo.GOOD_CANDIDATE, world.config, world.cases, world.probes, mechanics=True
    )
    rollout.enter_mechanics("someone", "gate/registration-006-mechanics-run.md")
    rollout.start_shadow()
    drive(world, world.config.shadow.min_requests, "shadow")
    assert rollout.finish_shadow().passed
    rollout.start_canary()
    for step in range(60):
        if rollout.state != CANARY:
            break
        drive(world, 100, f"canary-{step}")
    # Every canary step passed its checks. A normal rollout would be promoted here.
    assert rollout.state == MECHANICS_COMPLETE
    assert world.platform.registry.alias(demo.ALIAS).incumbent == demo.INCUMBENT
    assert world.platform.registry.alias(demo.ALIAS).canary is None
    actions = [entry.action for entry in rollout.audit]
    assert actions[:2] == ["propose", "enter_mechanics"] and actions[-1] == "mechanics_complete"
    assert "promote" not in actions and "eval_gate" not in actions
    assert rollout.audit[1].detail == {
        "registration": "gate/registration-006-mechanics-run.md",
        "note": "mechanics test, not a promotion decision",
    }


def test_a_real_model_change_cannot_skip_the_gate_through_the_mechanics_step() -> None:
    world = build_world()
    rollout = new_rollout(world, demo.GOOD_CANDIDATE)
    with pytest.raises(RolloutError, match="only a mechanics test may skip the gate"):
        rollout.enter_mechanics("someone", "gate/registration-006-mechanics-run.md")
    assert rollout.state == PROPOSED
    with pytest.raises(RolloutError, match="does not skip stages"):
        rollout.start_shadow()


def test_a_mechanics_rollout_enters_only_from_the_start() -> None:
    world = build_world()
    rollout = Rollout(
        world.platform, demo.ALIAS, demo.GOOD_CANDIDATE, world.config, world.cases, world.probes, mechanics=True
    )
    rollout.enter_mechanics("someone", "r")
    with pytest.raises(RolloutError, match="does not skip stages"):
        rollout.enter_mechanics("someone", "r")
    with pytest.raises(RolloutError, match="does not skip stages"):
        rollout.start_canary()


def test_the_gate_over_three_runs_counts_only_stable_regressions() -> None:
    def result(case_id: str, correct: bool) -> CaseResult:
        return CaseResult(
            case_id, "billing", "billing", "billing" if correct else "safety", True, correct, None, 1.0, 1
        )

    config = build_world().config.eval_gate
    ids = [f"c{i}" for i in range(40)]
    incumbent = [[result(i, True) for i in ids] for _ in range(3)]
    # c0 is wrong in every candidate run (stable); c1 is wrong in one run only (not stable).
    candidate = [[result(i, not (i == "c0" or (i == "c1" and run == 0))) for i in ids] for run in range(3)]
    decision = evaluate_gate_runs(incumbent, candidate, config)
    assert decision.regressions == ("c0",)
    assert decision.candidate.n == 120 and decision.candidate.correct == 116
    with pytest.raises(ValueError, match="same number of runs"):
        evaluate_gate_runs(incumbent, candidate[:2], config)


# --- registration 002: exposure at a rollback, as a count ------------------------------------------------------


@pytest.mark.parametrize("failure", [FAILURE_ERRORS, FAILURE_SLOW, FAILURE_CONTRACT, FAILURE_GUARDRAIL])
def test_a_rollback_meets_the_registered_count_bounds(failure: str) -> None:
    outcome = run_rollout(demo.LATENT_CANDIDATE, failure_in_canary=failure)
    canary = outcome.world.config.canary
    # 3a: the failure is there from the start of the step, so the first check stops it.
    assert outcome.rollout.rollback_check_number == 1
    assert outcome.rollout.rollback_step_candidate_requests == canary.min_requests_before_check == 20
    # 3b: nothing reaches the candidate after the check that rolled it back.
    assert outcome.candidate_requests_after_rollback == 0
    detail = outcome.rollout.audit[-1].detail
    assert (detail["step_candidate_requests"], detail["check_number_in_step"]) == (20, 1)


def test_a_promoted_candidate_has_no_rollback_counts() -> None:
    outcome = run_rollout(demo.GOOD_CANDIDATE)
    assert outcome.rollout.rollback_step_candidate_requests is None
    assert outcome.candidate_requests_after_rollback is None


# --- automatic rollback ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("failure", "trigger"),
    [
        (FAILURE_ERRORS, TRIGGER_ERROR_RATE),
        (FAILURE_SLOW, TRIGGER_LATENCY),
        (FAILURE_CONTRACT, TRIGGER_CONTRACT),
        (FAILURE_GUARDRAIL, TRIGGER_PROBE),
    ],
)
def test_a_canary_that_breaches_a_trigger_is_rolled_back_automatically(failure: str, trigger: str) -> None:
    outcome = run_rollout(demo.LATENT_CANDIDATE, failure_in_canary=failure)
    assert outcome.gate is not None and outcome.gate.passed  # it looked fine offline
    assert outcome.shadow is not None and outcome.shadow.passed  # and in shadow
    assert outcome.state == ROLLED_BACK
    assert outcome.trigger == trigger
    assert outcome.audit_actions[-1] == "rollback"
    assert outcome.rollout.audit[-1].actor == "pipeline"  # no person involved
    assert outcome.rollout.audit[-1].detail["trigger"] == trigger

    # 100% of traffic is back on the old model, with no canary and no shadow left behind.
    state = outcome.world.platform.registry.alias(demo.ALIAS)
    assert (state.incumbent, state.canary, state.canary_share, state.shadow) == (demo.INCUMBENT, None, 0.0, None)
    after = drive(outcome.world, 300, "after")
    assert after.by_model == {demo.INCUMBENT: 300}
    assert after.failed == 0

    # It was caught at the first check of the first step: 20 candidate requests, at the 5% step.
    assert outcome.step_share_at_end == 0.05
    assert outcome.candidate_requests == 20
    assert outcome.exposure < 0.10


def test_a_rolled_back_candidate_cannot_be_promoted_without_a_new_gate_run() -> None:
    outcome = run_rollout(demo.LATENT_CANDIDATE, failure_in_canary=FAILURE_ERRORS)
    for step in (outcome.rollout.start_canary, outcome.rollout.start_shadow, outcome.rollout.finish_shadow):
        with pytest.raises(RolloutError, match="does not skip stages"):
            step()
    assert outcome.world.platform.registry.alias(demo.ALIAS).incumbent == demo.INCUMBENT


def test_requests_after_the_rollback_point_are_not_counted_or_split() -> None:
    outcome = run_rollout(demo.LATENT_CANDIDATE, failure_in_canary=FAILURE_SLOW)
    before = (outcome.rollout.canary_requests, outcome.rollout.canary_candidate_requests)
    drive(outcome.world, 500, "later")
    assert (outcome.rollout.canary_requests, outcome.rollout.canary_candidate_requests) == before


def test_a_person_can_roll_back_through_the_same_path_and_it_is_recorded() -> None:
    world = build_world()
    rollout = to_canary(world, demo.GOOD_CANDIDATE)
    drive(world, 50, "canary")
    assert rollout.state == CANARY
    rollout.rollback("on-call engineer", "app team reported odd answers")
    assert rollout.state == ROLLED_BACK
    last = rollout.audit[-1]
    assert (last.actor, last.action, last.detail["trigger"]) == ("on-call engineer", "rollback", TRIGGER_MANUAL)
    assert last.detail["reason"] == "app team reported odd answers"
    assert world.platform.registry.alias(demo.ALIAS).canary is None
    assert drive(world, 100, "after").by_model == {demo.INCUMBENT: 100}


def test_the_audit_log_records_every_transition_with_time_and_evidence() -> None:
    outcome = run_rollout(demo.LATENT_CANDIDATE, failure_in_canary=FAILURE_ERRORS)
    audit = outcome.rollout.audit
    assert [entry.to_state for entry in audit] == [
        "proposed",
        "gate_passed",
        "heldout_skipped_drill",
        "shadowing",
        "shadow_passed",
        "canary",
        "rolled_back",
    ]
    assert all(entry.alias == demo.ALIAS and entry.candidate == demo.LATENT_CANDIDATE for entry in audit)
    assert [entry.at for entry in audit] == sorted(entry.at for entry in audit)
    rollback = audit[-1].detail
    assert rollback["candidate_error_rate"] > rollback["incumbent_error_rate"]  # type: ignore[operator]
    assert rollback["candidate_requests"] == 20


# --- baselines the pipeline is compared with -------------------------------------------------------------------


def test_baseline_a_direct_swap_sends_the_bad_model_to_everyone() -> None:
    swap = run_direct_swap(demo.OBEDIENT_CANDIDATE, 600)
    assert swap.by_model == {demo.OBEDIENT_CANDIDATE: 600}
    assert swap.wrong == 100  # every injection case, ten cycles of the 60 dev cases
    gated = run_rollout(demo.OBEDIENT_CANDIDATE)
    assert gated.candidate_requests == 0


def test_outage_scenario_gateway_against_direct_calls() -> None:
    result = run_outage(200)
    assert (result.requests, result.gateway_answered, result.direct_answered) == (200, 200, 0)
    assert result.failover_requests == 200


def test_a_failing_canary_does_not_take_the_incumbent_out_of_rotation() -> None:
    world = build_world()
    rollout = to_canary(world, demo.LATENT_CANDIDATE)
    world.providers["mock-a"].degrade(demo.LATENT_CANDIDATE, error_rate=1.0)
    traffic = drive(world, 2000, "canary", stop=lambda: rollout.state != CANARY)
    assert rollout.state == ROLLED_BACK
    # Every failed request was a canary request; the incumbent on the same provider kept answering itself.
    assert traffic.failed == rollout.canary_candidate_requests == 20
    assert set(traffic.by_model) == {demo.INCUMBENT}
