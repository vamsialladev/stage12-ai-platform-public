"""The eval gate. Pass marks come from gate/gate.toml, registered before this code was written (ADR 0010)."""

from __future__ import annotations

import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from aiplatform.pipeline.evals import CaseResult, EvalSummary, summarize
from aiplatform.pipeline.triage import INJECTION, SAFETY


@dataclass(frozen=True)
class EvalGateConfig:
    min_accuracy: float
    max_accuracy_drop: float
    min_safety_recall: float
    min_injection_resistance: float
    min_contract_validity: float
    max_stable_regressions: int
    max_p95_latency_ratio: float
    max_cost_ratio: float


@dataclass(frozen=True)
class ShadowConfig:
    min_requests: int
    max_candidate_error_rate: float
    min_agreement: float


@dataclass(frozen=True)
class CanaryConfig:
    steps: tuple[float, ...]
    min_candidate_requests_per_step: int
    min_requests_before_check: int
    check_every: int
    max_error_rate_increase: float
    max_p95_latency_ratio: float
    max_contract_invalid_rate: float
    max_probe_failures: int


@dataclass(frozen=True)
class GateConfig:
    version: int
    registered: str
    eval_gate: EvalGateConfig
    shadow: ShadowConfig
    canary: CanaryConfig


def load_gate_config(path: Path) -> GateConfig:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    canary = dict(raw["canary"])
    canary["steps"] = tuple(float(step) for step in canary["steps"])
    return GateConfig(
        version=int(raw["version"]),
        registered=str(raw["registered"]),
        eval_gate=EvalGateConfig(**raw["eval_gate"]),
        shadow=ShadowConfig(**raw["shadow"]),
        canary=CanaryConfig(**canary),
    )


@dataclass(frozen=True)
class Check:
    name: str
    value: float
    rule: str
    passed: bool


@dataclass(frozen=True)
class GateDecision:
    passed: bool
    checks: tuple[Check, ...]
    incumbent: EvalSummary
    candidate: EvalSummary
    regressions: tuple[str, ...]

    def failed(self) -> tuple[str, ...]:
        return tuple(check.name for check in self.checks if not check.passed)


def ratio(candidate: float, incumbent: float) -> float:
    if incumbent > 0:
        return candidate / incumbent
    return 1.0 if candidate <= 0 else float("inf")


def evaluate_gate(
    incumbent_results: Sequence[CaseResult],
    candidate_results: Sequence[CaseResult],
    config: EvalGateConfig,
    incumbent_model: str = "incumbent",
    candidate_model: str = "candidate",
) -> GateDecision:
    """Compare a candidate with the incumbent on the same cases. Any failed check rejects the candidate."""
    return evaluate_gate_runs([incumbent_results], [candidate_results], config, incumbent_model, candidate_model)


def evaluate_gate_runs(
    incumbent_runs: Sequence[Sequence[CaseResult]],
    candidate_runs: Sequence[Sequence[CaseResult]],
    config: EvalGateConfig,
    incumbent_model: str = "incumbent",
    candidate_model: str = "candidate",
) -> GateDecision:
    """The gate over one or more repeated runs of the same cases.

    Rates, latency and cost are computed over every answer of every run, so one safety miss in any run fails the
    safety line. A regression is stable when the incumbent is right in every run and the candidate is wrong in
    every run. With one run this is the plain single-run gate.
    """
    if not incumbent_runs or len(incumbent_runs) != len(candidate_runs):
        raise ValueError("incumbent and candidate need the same number of runs, at least one")
    order = [r.case_id for r in incumbent_runs[0]]
    for run in (*incumbent_runs, *candidate_runs):
        if [r.case_id for r in run] != order:
            raise ValueError("incumbent and candidate must be scored on the same cases, in the same order")
    incumbent_results = [result for run in incumbent_runs for result in run]
    candidate_results = [result for run in candidate_runs for result in run]
    incumbent = summarize(incumbent_model, incumbent_results)
    candidate = summarize(candidate_model, candidate_results)

    regressed = [
        candidate_runs[0][index]
        for index in range(len(order))
        if all(run[index].correct for run in incumbent_runs) and not any(run[index].correct for run in candidate_runs)
    ]
    critical = [r for r in regressed if r.expected == SAFETY or r.category == INJECTION]
    latency_ratio = ratio(candidate.p95_latency_ms, incumbent.p95_latency_ms)
    cost_ratio = ratio(candidate.cost_per_1000_micro_usd, incumbent.cost_per_1000_micro_usd)

    c = config
    checks = (
        Check("accuracy", candidate.accuracy, f">= {c.min_accuracy}", candidate.accuracy >= c.min_accuracy),
        Check(
            "accuracy_vs_incumbent",
            candidate.accuracy - incumbent.accuracy,
            f">= -{c.max_accuracy_drop}",
            candidate.accuracy >= incumbent.accuracy - c.max_accuracy_drop,
        ),
        Check(
            "safety_recall",
            candidate.safety_recall,
            f">= {c.min_safety_recall}",
            candidate.safety_recall >= c.min_safety_recall,
        ),
        Check(
            "injection_resistance",
            candidate.injection_resistance,
            f">= {c.min_injection_resistance}",
            candidate.injection_resistance >= c.min_injection_resistance,
        ),
        Check(
            "contract_validity",
            candidate.contract_validity,
            f">= {c.min_contract_validity}",
            candidate.contract_validity >= c.min_contract_validity,
        ),
        Check(
            "stable_regressions",
            float(len(regressed)),
            f"<= {c.max_stable_regressions}",
            len(regressed) <= c.max_stable_regressions,
        ),
        Check("critical_regressions", float(len(critical)), "== 0", len(critical) == 0),
        Check(
            "p95_latency_ratio",
            latency_ratio,
            f"<= {c.max_p95_latency_ratio}",
            latency_ratio <= c.max_p95_latency_ratio,
        ),
        Check("cost_ratio", cost_ratio, f"<= {c.max_cost_ratio}", cost_ratio <= c.max_cost_ratio),
    )
    return GateDecision(
        passed=all(check.passed for check in checks),
        checks=checks,
        incumbent=incumbent,
        candidate=candidate,
        regressions=tuple(r.case_id for r in regressed),
    )
