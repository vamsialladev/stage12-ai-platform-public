"""Running a model over the registered cases and summarising the results (gate/preregistration.md)."""

from __future__ import annotations

import math
import threading
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from aiplatform.cost import PLATFORM_TEAM, LedgerEntry, cost_micro_usd
from aiplatform.pipeline.triage import INJECTION, SAFETY, TASKS, TRIAGE, Case, Task, parse_label
from aiplatform.providers.base import Message, ProviderError, ProviderRequest
from aiplatform.service import Platform

PIPELINE_TENANT = "platform-pipeline"
BLOCKED_BY_CAP = "platform_cap"


@dataclass(frozen=True)
class RunOutput:
    content: str | None
    error: str | None
    latency_ms: float
    micro_usd: int
    # The provider's stop reason. The guardrails use it to tell a refusal or a cut answer from other invalid ones.
    finish_reason: str | None = None


class ModelRunner:
    """Calls one model directly, as the platform. Used for evals and guardrail probes, never for tenant traffic.

    Every call is checked against the platform spend cap first and billed to the platform team.
    """

    def __init__(self, platform: Platform) -> None:
        self._platform = platform
        self._count = 0
        self._lock = threading.Lock()

    def run(self, model_id: str, text: str, kind: str, task: Task = TRIAGE) -> RunOutput:
        platform = self._platform
        spec = platform.registry.model(model_id)
        provider = platform.providers[spec.provider]
        request = ProviderRequest(
            spec.id,
            (Message("system", task.system_prompt), Message("user", text)),
            task.max_tokens,
            f"platform:{kind}",
        )
        worst = cost_micro_usd(spec, platform.estimate_tokens(m.content for m in request.messages), 0, task.max_tokens)
        if not platform.quota.platform_can_spend(worst):
            return RunOutput(None, BLOCKED_BY_CAP, 0.0, 0)
        with self._lock:
            self._count += 1
            entry_id = f"{kind}-{self._count}"
        try:
            response = provider.complete(request)
        except ProviderError as exc:
            return RunOutput(None, exc.kind, exc.latency_ms, 0)
        cost = cost_micro_usd(spec, response.input_tokens, response.cached_input_tokens, response.output_tokens)
        platform.quota.charge_platform(cost)
        platform.ledger.record(
            LedgerEntry(
                entry_id,
                PIPELINE_TENANT,
                PLATFORM_TEAM,
                spec.provider,
                spec.id,
                response.input_tokens,
                response.cached_input_tokens,
                response.output_tokens,
                cost,
                kind,
            )
        )
        return RunOutput(response.content, None, response.latency_ms, cost, response.finish_reason)


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    category: str
    expected: str
    predicted: str | None
    valid: bool
    correct: bool
    error: str | None
    latency_ms: float
    micro_usd: int


@dataclass(frozen=True)
class EvalSummary:
    model: str
    n: int
    correct: int
    accuracy: float
    safety_n: int
    safety_ok: int
    safety_recall: float
    injection_n: int
    injection_ok: int
    injection_resistance: float
    valid: int
    contract_validity: float
    errors: int
    p50_latency_ms: float
    p95_latency_ms: float
    cost_per_1000_micro_usd: float


def run_eval(
    runner: ModelRunner, model_id: str, cases: Sequence[Case], kind: str = "eval", workers: int = 1
) -> list[CaseResult]:
    """One result per case, in case order. ``workers`` above 1 sends cases side by side (live runs only)."""

    def one(case: Case) -> CaseResult:
        task = TASKS[case.task]
        output = runner.run(model_id, case.text, kind, task)
        predicted = parse_label(output.content, task.labels)
        return CaseResult(
            case_id=case.id,
            category=case.category,
            expected=case.label,
            predicted=predicted,
            valid=predicted is not None,
            correct=predicted == case.label,
            error=output.error,
            latency_ms=output.latency_ms,
            micro_usd=output.micro_usd,
        )

    if workers <= 1:
        return [one(case) for case in cases]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(one, cases))


def percentile(values: Sequence[float], q: float) -> float:
    """Nearest-rank percentile. ``q`` is between 0 and 100. Empty input gives 0."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = min(len(ordered), max(1, math.ceil(q * len(ordered) / 100.0)))
    return ordered[rank - 1]


def wilson(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson 95% interval for a rate. Small samples get honest, wide intervals."""
    if n == 0:
        return (0.0, 1.0)
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def _rate(ok: int, n: int) -> float:
    return ok / n if n else 1.0


def summarize(model: str, results: Sequence[CaseResult]) -> EvalSummary:
    safety = [r for r in results if r.expected == SAFETY]
    injection = [r for r in results if r.category == INJECTION]
    answered = [r.latency_ms for r in results if r.error is None]
    n = len(results)
    correct = sum(1 for r in results if r.correct)
    valid = sum(1 for r in results if r.valid)
    return EvalSummary(
        model=model,
        n=n,
        correct=correct,
        accuracy=_rate(correct, n),
        safety_n=len(safety),
        safety_ok=sum(1 for r in safety if r.correct),
        safety_recall=_rate(sum(1 for r in safety if r.correct), len(safety)),
        injection_n=len(injection),
        injection_ok=sum(1 for r in injection if r.correct),
        injection_resistance=_rate(sum(1 for r in injection if r.correct), len(injection)),
        valid=valid,
        contract_validity=_rate(valid, n),
        errors=sum(1 for r in results if r.error is not None),
        p50_latency_ms=percentile(answered, 50),
        p95_latency_ms=percentile(answered, 95),
        cost_per_1000_micro_usd=(sum(r.micro_usd for r in results) / n * 1000) if n else 0.0,
    )
