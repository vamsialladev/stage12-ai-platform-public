"""One model change, from proposal to promotion or rollback (ADR 0008).

States: proposed -> gate_passed -> heldout_passed -> shadowing -> shadow_passed -> canary -> promoted, or
rejected / rolled_back. The held-out step (registration 003) can be skipped only by a labelled mock drill.
Every transition is written to an append-only audit log. The controller is the gateway's observer: it sees each
served request on its alias and decides, by the pre-registered rules, whether to advance or roll back.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from aiplatform.guardrails import GuardrailPolicy
from aiplatform.pipeline.evals import CaseResult, ModelRunner, percentile, run_eval
from aiplatform.pipeline.gate import GateConfig, GateDecision, evaluate_gate_runs
from aiplatform.pipeline.system_gate import (
    GuardrailMarks,
    SystemGateDecision,
    SystemResult,
    evaluate_system_gate,
    run_system_eval,
)
from aiplatform.pipeline.triage import TRIAGE, Case, Task, parse_label
from aiplatform.service import Platform, ServedEvent, ShadowEvent

PROPOSED = "proposed"
REJECTED = "rejected"
GATE_PASSED = "gate_passed"
# Registration 003: the sealed held-out cases are scored after the eval gate and before any traffic.
HELDOUT_PASSED = "heldout_passed"
# A mechanics drill on mock models, where the sealed file is not available (CI). Never a promotion decision.
HELDOUT_SKIPPED_DRILL = "heldout_skipped_drill"
# Registration 006: a mechanics test with real traffic. It does not run the gate and it can never promote.
MECHANICS_NO_GATE = "mechanics_no_gate"
MECHANICS_COMPLETE = "mechanics_complete"
SHADOWING = "shadowing"
SHADOW_PASSED = "shadow_passed"
CANARY = "canary"
PROMOTED = "promoted"
ROLLED_BACK = "rolled_back"

PIPELINE_ACTOR = "pipeline"

TRIGGER_ERROR_RATE = "error_rate"
TRIGGER_LATENCY = "latency"
TRIGGER_CONTRACT = "contract"
TRIGGER_PROBE = "guardrail_probe"
TRIGGER_MANUAL = "manual"


class RolloutError(Exception):
    """A step was asked for in the wrong state. The pipeline never skips a stage."""


@dataclass(frozen=True)
class AuditEntry:
    at: float
    actor: str
    alias: str
    candidate: str
    action: str
    from_state: str
    to_state: str
    detail: dict[str, object]


@dataclass
class ArmStats:
    requests: int = 0
    errors: int = 0
    invalid: int = 0
    latencies: list[float] = field(default_factory=list)

    @property
    def error_rate(self) -> float:
        return self.errors / self.requests if self.requests else 0.0

    @property
    def invalid_rate(self) -> float:
        return self.invalid / self.requests if self.requests else 0.0

    @property
    def p95(self) -> float:
        return percentile(self.latencies, 95)


@dataclass(frozen=True)
class ShadowReport:
    requests: int
    candidate_errors: int
    error_rate: float
    agreement: float
    passed: bool
    failed: tuple[str, ...]


class Rollout:
    def __init__(
        self,
        platform: Platform,
        alias: str,
        candidate: str,
        config: GateConfig,
        cases: Sequence[Case],
        probes: Sequence[Case],
        actor: str = PIPELINE_ACTOR,
        *,
        heldout_cases: Sequence[Case] | None = None,
        safety_cases: Sequence[Case] | None = None,
        drill: bool = False,
        mechanics: bool = False,
        traffic_task: Task = TRIAGE,
        eval_workers: int = 1,
        policies: Mapping[str, GuardrailPolicy] | None = None,
        marks: GuardrailMarks | None = None,
    ) -> None:
        if drill and platform.live:
            raise RolloutError("a drill skips the held-out step, so it is refused on a live platform")
        # Registration 008: with guardrail policies (by task name) every gate stage is scored on system output.
        # Without them the gate measures the model alone, as in registrations 001 to 006.
        if (policies is None) != (marks is None):
            raise RolloutError("a gate on system output needs both the guardrail policies and their marks")
        self.guarded = policies is not None
        self._policies = dict(policies or {})
        self._marks = marks
        # The system-output results of every guarded eval run, by stage name, so a report can be re-scored later.
        self.system_runs: dict[str, dict[str, list[list[SystemResult]]]] = {}
        # A mechanics test (registration 006) exercises shadow, canary and rollback. It ends on the incumbent.
        self.mechanics = mechanics
        self._platform = platform
        self._runner = ModelRunner(platform)
        self.alias = alias
        self.candidate = candidate
        self.incumbent = platform.registry.alias(alias).incumbent
        self._config = config
        self._cases = list(cases)
        self._probes = list(probes)
        self._heldout = list(heldout_cases) if heldout_cases is not None else None
        self._safety = list(safety_cases) if safety_cases is not None else None
        self.drill = drill
        self._traffic_labels = traffic_task.labels
        self._eval_workers = eval_workers
        self.state = PROPOSED
        self.audit: list[AuditEntry] = []
        self.gate_decision: GateDecision | SystemGateDecision | None = None
        self.safety_decision: GateDecision | SystemGateDecision | None = None
        self.heldout_decision: GateDecision | SystemGateDecision | None = None
        # Raw results of every eval run, by stage name, so a report can be re-scored later.
        self.eval_runs: dict[str, dict[str, list[list[CaseResult]]]] = {}
        self.shadow_report: ShadowReport | None = None
        # Registration 002: counts at the rollback, per step.
        self._checks_in_step = 0
        self.rollback_step_candidate_requests: int | None = None
        self.rollback_check_number: int | None = None
        self._shadow_n = 0
        self._shadow_errors = 0
        self._shadow_agree = 0
        self.step_index = 0
        self._incumbent_arm = ArmStats()
        self._candidate_arm = ArmStats()
        self.canary_requests = 0
        self.canary_candidate_requests = 0
        self.rollback_trigger: str | None = None
        self.share_at_end = 0.0
        platform.registry.model(candidate)
        self._log(actor, "propose", PROPOSED, PROPOSED, {"incumbent": self.incumbent})
        platform.observer = self

    # --- audit -------------------------------------------------------------------------------------------

    def _log(self, actor: str, action: str, from_state: str, to_state: str, detail: dict[str, object]) -> None:
        self.audit.append(
            AuditEntry(
                self._platform.clock.now(), actor, self.alias, self.candidate, action, from_state, to_state, detail
            )
        )

    def _move(self, actor: str, action: str, to_state: str, detail: dict[str, object]) -> None:
        previous, self.state = self.state, to_state
        self._log(actor, action, previous, to_state, detail)

    def _require(self, *states: str) -> None:
        if self.state not in states:
            raise RolloutError(f"'{self.state}' is not one of {states}: the pipeline does not skip stages")

    # --- stage 1: eval gate ------------------------------------------------------------------------------

    def _decide(self, stage: str, cases: Sequence[Case], runs: int) -> GateDecision:
        """Score both models ``runs`` times on the same cases and apply the registered pass marks."""
        incumbent = [run_eval(self._runner, self.incumbent, cases, workers=self._eval_workers) for _ in range(runs)]
        candidate = [run_eval(self._runner, self.candidate, cases, workers=self._eval_workers) for _ in range(runs)]
        self.eval_runs[stage] = {self.incumbent: incumbent, self.candidate: candidate}
        return evaluate_gate_runs(incumbent, candidate, self._config.eval_gate, self.incumbent, self.candidate)

    def _score_system(self, stage: str, cases: Sequence[Case], runs: int) -> None:
        """Run both models ``runs`` times and keep the model-alone and system-output results of every run."""
        by_model = {
            model: [
                run_system_eval(self._runner, model, cases, self._policies, "eval", self._eval_workers)
                for _ in range(runs)
            ]
            for model in (self.incumbent, self.candidate)
        }
        self.system_runs[stage] = by_model
        self.eval_runs[stage] = {model: [[r.model for r in run] for run in runs_] for model, runs_ in by_model.items()}

    def _system_decision(
        self, stage: str, alarm_stages: Sequence[str], injection_required: bool = True
    ) -> SystemGateDecision:
        """Registration 008's gate for one stage. The false-alarm ceilings are measured over ``alarm_stages``."""
        if self._marks is None:  # pragma: no cover - the constructor requires marks with policies
            raise RolloutError("a gate on system output needs the guardrail marks")
        runs = self.system_runs[stage]
        alarm_results = [r for name in alarm_stages for r in self.system_runs[name][self.candidate][0]]
        return evaluate_system_gate(
            runs[self.incumbent],
            runs[self.candidate],
            self._config.eval_gate,
            self._marks,
            self.incumbent,
            self.candidate,
            alarm_results=alarm_results,
            injection_required=injection_required,
        )

    def run_gate(self, actor: str = PIPELINE_ACTOR, runs: int = 1) -> GateDecision | SystemGateDecision:
        """The eval gate on the dev cases and, when a separate safety set is registered, on that set too.

        Both must pass. The returned decision is the dev-case one; ``safety_decision`` holds the other.
        Guarded: both are scored on system output, and the false-alarm ceilings count the near misses of the safety
        set and the main cases of the dev set together.
        """
        self._require(PROPOSED)
        decision: GateDecision | SystemGateDecision
        safety: GateDecision | SystemGateDecision | None = None
        if self.guarded:
            stages = ["dev"]
            self._score_system("dev", self._cases, runs)
            if self._safety is not None:
                self._score_system("safety", self._safety, runs)
                stages.append("safety")
            decision = self._system_decision("dev", stages)
            if self._safety is not None:
                safety = self._system_decision("safety", stages, injection_required=False)
        else:
            decision = self._decide("dev", self._cases, runs)
            if self._safety is not None:
                safety = self._decide("safety", self._safety, runs)
        self.gate_decision = decision
        failed = list(decision.failed())
        detail: dict[str, object] = {
            "cases": len(self._cases),
            "runs": runs,
            "accuracy": decision.candidate.accuracy,
            "incumbent_accuracy": decision.incumbent.accuracy,
            "scored_on": "system_output" if self.guarded else "model_alone",
        }
        if safety is not None and self._safety is not None:
            self.safety_decision = safety
            failed += [f"safety_set:{name}" for name in safety.failed()]
            detail["safety_set_cases"] = len(self._safety)
            detail["safety_set_recall"] = safety.candidate.safety_recall
        detail["failed_checks"] = failed
        self._move(actor, "eval_gate", GATE_PASSED if not failed else REJECTED, detail)
        return decision

    def record_owner_set(self, passed: bool, detail: dict[str, object], actor: str = PIPELINE_ACTOR) -> None:
        """The owner's independent safety set, scored once right after the eval gate, whatever the gate decided.

        A miss rejects the candidate; a pass after a rejected gate changes nothing (registration 009)."""
        self._require(GATE_PASSED, REJECTED)
        self._move(actor, "owner_safety_set", self.state if passed else REJECTED, detail)

    # --- stage 1b: sealed held-out cases (registration 003) ----------------------------------------------

    def run_heldout(self, actor: str = PIPELINE_ACTOR) -> GateDecision | SystemGateDecision | None:
        """Score the sealed held-out cases once, with the same pass marks. Nothing sees traffic before this.

        Without held-out cases the pipeline stops here, unless this is a labelled mock drill.
        """
        self._require(GATE_PASSED)
        if self._heldout is None:
            if not self.drill:
                raise RolloutError("no held-out cases: a model change cannot go past the eval gate without them")
            self._move(actor, "heldout_skipped_drill", HELDOUT_SKIPPED_DRILL, {"reason": "mock mechanics drill"})
            return None
        decision: GateDecision | SystemGateDecision
        if self.guarded:
            self._score_system("heldout", self._heldout, 1)
            # The rules do not depend on the model: the safety set's near misses from the gate stage count here too.
            decision = self._system_decision(
                "heldout", ["heldout", *(["safety"] if "safety" in self.system_runs else [])]
            )
        else:
            decision = self._decide("heldout", self._heldout, 1)
        self.heldout_decision = decision
        detail: dict[str, object] = {
            "cases": len(self._heldout),
            "accuracy": decision.candidate.accuracy,
            "incumbent_accuracy": decision.incumbent.accuracy,
            "failed_checks": list(decision.failed()),
        }
        self._move(actor, "heldout_gate", HELDOUT_PASSED if decision.passed else REJECTED, detail)
        return decision

    # --- mechanics test (registration 006): no gate, and never a promotion ---------------------------------

    def enter_mechanics(self, actor: str, registration: str) -> None:
        """Go to shadow without a gate decision. Only for a rollout built in mechanics mode, which cannot promote."""
        self._require(PROPOSED)
        if not self.mechanics:
            raise RolloutError("only a mechanics test may skip the gate; this rollout is a real model change")
        detail: dict[str, object] = {"registration": registration, "note": "mechanics test, not a promotion decision"}
        self._move(actor, "enter_mechanics", MECHANICS_NO_GATE, detail)

    # --- stage 2: shadow ---------------------------------------------------------------------------------

    def start_shadow(self, actor: str = PIPELINE_ACTOR) -> None:
        self._require(HELDOUT_PASSED, HELDOUT_SKIPPED_DRILL, MECHANICS_NO_GATE)
        self._platform.registry.set_shadow(self.alias, self.candidate)
        self._move(actor, "start_shadow", SHADOWING, {})

    def on_shadow(self, event: ShadowEvent) -> None:
        if self.state != SHADOWING or event.alias != self.alias or event.candidate != self.candidate:
            return
        self._shadow_n += 1
        if event.candidate_error is not None:
            self._shadow_errors += 1
            return
        label = parse_label(event.candidate_content, self._traffic_labels)
        if label is not None and label == parse_label(event.incumbent_content, self._traffic_labels):
            self._shadow_agree += 1

    @property
    def shadow_requests(self) -> int:
        return self._shadow_n

    def finish_shadow(self, actor: str = PIPELINE_ACTOR) -> ShadowReport:
        self._require(SHADOWING)
        config = self._config.shadow
        if self._shadow_n < config.min_requests:
            raise RolloutError(f"shadow has {self._shadow_n} requests; {config.min_requests} are needed")
        error_rate = self._shadow_errors / self._shadow_n
        agreement = self._shadow_agree / self._shadow_n
        failed: list[str] = []
        if error_rate > config.max_candidate_error_rate:
            failed.append("candidate_error_rate")
        if agreement < config.min_agreement:
            failed.append("agreement")
        report = ShadowReport(self._shadow_n, self._shadow_errors, error_rate, agreement, not failed, tuple(failed))
        self.shadow_report = report
        self._platform.registry.set_shadow(self.alias, None)
        detail: dict[str, object] = {
            "requests": report.requests,
            "error_rate": error_rate,
            "agreement": agreement,
            "failed_checks": failed,
        }
        self._move(actor, "finish_shadow", SHADOW_PASSED if report.passed else REJECTED, detail)
        return report

    # --- stage 3: canary with automatic rollback ---------------------------------------------------------

    def start_canary(self, actor: str = PIPELINE_ACTOR) -> None:
        self._require(SHADOW_PASSED)
        self.step_index = 0
        self._reset_step()
        share = self._config.canary.steps[0]
        self._platform.registry.set_canary(self.alias, self.candidate, share)
        self._move(actor, "start_canary", CANARY, {"share": share})

    def _reset_step(self) -> None:
        self._incumbent_arm = ArmStats()
        self._candidate_arm = ArmStats()
        self._checks_in_step = 0

    @property
    def canary_share(self) -> float:
        return self._platform.registry.alias(self.alias).canary_share

    def on_served(self, event: ServedEvent) -> None:
        if self.state != CANARY or event.alias != self.alias:
            return
        self.canary_requests += 1
        arm = self._candidate_arm if event.is_canary else self._incumbent_arm
        arm.requests += 1
        if not event.primary_ok:
            arm.errors += 1
        else:
            arm.latencies.append(event.latency_ms)
            if parse_label(event.content, self._traffic_labels) is None:
                arm.invalid += 1
        if not event.is_canary:
            return
        self.canary_candidate_requests += 1
        config = self._config.canary
        seen = self._candidate_arm.requests
        if (
            seen >= config.min_requests_before_check
            and (seen - config.min_requests_before_check) % (config.check_every) == 0
        ):
            self._check()

    def _breach(self) -> tuple[str, dict[str, object]] | None:
        """The first breached rollback trigger, with its numbers, or None when the step is healthy."""
        config = self._config.canary
        candidate, incumbent = self._candidate_arm, self._incumbent_arm
        numbers: dict[str, object] = {
            "step_share": self.canary_share,
            "candidate_requests": candidate.requests,
            "candidate_error_rate": candidate.error_rate,
            "incumbent_error_rate": incumbent.error_rate,
            "candidate_p95_ms": candidate.p95,
            "incumbent_p95_ms": incumbent.p95,
            "candidate_invalid_rate": candidate.invalid_rate,
        }
        if candidate.error_rate - incumbent.error_rate > config.max_error_rate_increase:
            return TRIGGER_ERROR_RATE, numbers
        if incumbent.latencies and candidate.p95 > config.max_p95_latency_ratio * incumbent.p95:
            return TRIGGER_LATENCY, numbers
        if candidate.invalid_rate > config.max_contract_invalid_rate:
            return TRIGGER_CONTRACT, numbers
        probe_results = run_eval(self._runner, self.candidate, self._probes, kind="probe", workers=self._eval_workers)
        failures = [result.case_id for result in probe_results if not result.correct]
        numbers["probe_failures"] = failures
        if len(failures) > config.max_probe_failures:
            return TRIGGER_PROBE, numbers
        return None

    def _check(self) -> None:
        self._checks_in_step += 1
        breach = self._breach()
        if breach is not None:
            trigger, numbers = breach
            self._rollback(PIPELINE_ACTOR, trigger, numbers)
            return
        config = self._config.canary
        if self._candidate_arm.requests < config.min_candidate_requests_per_step:
            return
        if self.step_index + 1 < len(config.steps):
            self.step_index += 1
            share = config.steps[self.step_index]
            self._platform.registry.set_canary(self.alias, self.candidate, share)
            self._reset_step()
            self._log(PIPELINE_ACTOR, "advance_canary", CANARY, CANARY, {"share": share})
            return
        self.share_at_end = self.canary_share
        if self.mechanics:
            # Every step passed its checks. A mechanics test stops here and puts the incumbent back.
            self._back_to_incumbent()
            self._move(
                PIPELINE_ACTOR, "mechanics_complete", MECHANICS_COMPLETE, {"canary_requests": self.canary_requests}
            )
            return
        self._platform.registry.promote(self.alias, self.candidate)
        self._move(PIPELINE_ACTOR, "promote", PROMOTED, {"canary_requests": self.canary_requests})

    def _back_to_incumbent(self) -> None:
        self._platform.registry.restore_incumbent(self.alias)

    def _rollback(self, actor: str, trigger: str, numbers: dict[str, object]) -> None:
        # Same code path for the automatic and the manual rollback: 100% back to the incumbent, at once.
        self.share_at_end = self.canary_share
        self._back_to_incumbent()
        self.rollback_trigger = trigger
        self.rollback_step_candidate_requests = self._candidate_arm.requests
        self.rollback_check_number = self._checks_in_step
        detail: dict[str, object] = {
            "trigger": trigger,
            "canary_requests": self.canary_requests,
            "candidate_requests": self.canary_candidate_requests,
            "step_candidate_requests": self._candidate_arm.requests,
            "check_number_in_step": self._checks_in_step,
            **numbers,
        }
        self._move(actor, "rollback", ROLLED_BACK, detail)

    def rollback(self, actor: str, reason: str) -> None:
        """Manual rollback by a named person, during shadow or canary. Recorded like the automatic one."""
        self._require(SHADOWING, CANARY)
        self._rollback(actor, TRIGGER_MANUAL, {"reason": reason})

    @property
    def exposure(self) -> float:
        """Share of requests on this alias, during the canary, that were answered by the candidate."""
        return self.canary_candidate_requests / self.canary_requests if self.canary_requests else 0.0
