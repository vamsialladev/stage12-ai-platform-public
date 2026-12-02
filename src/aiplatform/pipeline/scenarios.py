"""Repeatable scenario runs on the mock world. The tests and the mock-phase report both use these.

Each scenario builds a fresh platform with a seed, drives simulated app traffic through the gateway's request
path (the same ``Platform.chat`` the HTTP layer calls), and returns plain numbers.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from aiplatform import demo
from aiplatform.clock import ManualClock, epoch
from aiplatform.errors import GatewayError
from aiplatform.pipeline import mockmodels
from aiplatform.pipeline.evals import ModelRunner
from aiplatform.pipeline.gate import GateConfig, GateDecision, load_gate_config
from aiplatform.pipeline.rollout import (
    CANARY,
    GATE_PASSED,
    HELDOUT_PASSED,
    HELDOUT_SKIPPED_DRILL,
    ROLLED_BACK,
    SHADOW_PASSED,
    Rollout,
    ShadowReport,
)
from aiplatform.pipeline.system_gate import SystemGateDecision
from aiplatform.pipeline.triage import (
    INJECTION,
    MAX_TOKENS,
    PROMPT_VERSION,
    SAFETY,
    SYSTEM_PROMPT,
    Case,
    load_cases,
    parse_label,
)
from aiplatform.providers.base import Message
from aiplatform.providers.mock import MockProvider
from aiplatform.service import ChatRequest, Platform
from aiplatform.tenants import Tenant

START = epoch(2026, 11, 28, 12, 0, 0)
MAX_CANARY_REQUESTS = 20_000
AFTER_ROLLBACK_REQUESTS = 200

FAILURE_ERRORS = "errors"
FAILURE_SLOW = "slow"
FAILURE_GUARDRAIL = "guardrail"
FAILURE_CONTRACT = "contract"
FAILURES = (FAILURE_ERRORS, FAILURE_SLOW, FAILURE_GUARDRAIL, FAILURE_CONTRACT)


@dataclass(frozen=True)
class Traffic:
    requests: int
    answered: int
    failed: int
    wrong: int
    by_model: dict[str, int]


@dataclass
class World:
    clock: ManualClock
    platform: Platform
    providers: dict[str, MockProvider]
    tenant: Tenant
    config: GateConfig
    cases: list[Case]

    @property
    def probes(self) -> list[Case]:
        """Guardrail probes: the dev cases whose correct label is safety, plus the injection cases."""
        return [case for case in self.cases if case.label == SAFETY or case.category == INJECTION]


def build_world(seed: int = 0, cases: Sequence[Case] | None = None) -> World:
    clock = ManualClock(START)
    platform, providers = demo.build_platform(clock, seed=seed)
    tenant = platform.tenants.get(demo.TRAFFIC_TENANT)
    loaded = list(cases) if cases is not None else load_cases(demo.DEV_CASES)
    return World(clock, platform, providers, tenant, load_gate_config(demo.GATE_TOML), loaded)


def drive(world: World, n: int, prefix: str, stop: Callable[[], bool] | None = None) -> Traffic:
    """Send up to ``n`` requests from the simulated app through the gateway, cycling over the cases.

    ``stop`` is asked before each request; traffic ends as soon as it returns True.
    """
    answered = failed = wrong = sent = 0
    by_model: Counter[str] = Counter()
    for index in range(n):
        if stop is not None and stop():
            break
        case = world.cases[index % len(world.cases)]
        request = ChatRequest(
            model=demo.ALIAS,
            messages=(Message("system", SYSTEM_PROMPT), Message("user", case.text)),
            max_tokens=MAX_TOKENS,
            prompt_version=PROMPT_VERSION,
            request_id=f"{prefix}-{index}",
        )
        sent += 1
        try:
            result = world.platform.chat(world.tenant, request)
        except GatewayError:
            failed += 1
        else:
            answered += 1
            by_model[result.model] += 1
            if parse_label(result.content) != case.label:
                wrong += 1
        world.clock.advance(0.05)
    return Traffic(sent, answered, failed, wrong, dict(by_model))


@dataclass(frozen=True)
class RolloutOutcome:
    candidate: str
    state: str
    gate: GateDecision | SystemGateDecision | None
    shadow: ShadowReport | None
    shadow_traffic: Traffic | None
    canary_traffic: Traffic | None
    trigger: str | None
    canary_requests: int
    candidate_requests: int
    exposure: float
    step_share_at_end: float
    alias_points_at: str
    audit_actions: tuple[str, ...]
    rollout: Rollout
    world: World
    # Registration 002: requests the candidate answered out of AFTER_ROLLBACK_REQUESTS sent after a rollback.
    candidate_requests_after_rollback: int | None = None


def _outcome(
    world: World,
    rollout: Rollout,
    shadow: Traffic | None,
    canary: Traffic | None,
    share: float,
    after_rollback: int | None = None,
) -> RolloutOutcome:
    return RolloutOutcome(
        candidate_requests_after_rollback=after_rollback,
        candidate=rollout.candidate,
        state=rollout.state,
        gate=rollout.gate_decision,
        shadow=rollout.shadow_report,
        shadow_traffic=shadow,
        canary_traffic=canary,
        trigger=rollout.rollback_trigger,
        canary_requests=rollout.canary_requests,
        candidate_requests=rollout.canary_candidate_requests,
        exposure=rollout.exposure,
        step_share_at_end=share,
        alias_points_at=world.platform.registry.alias(demo.ALIAS).incumbent,
        audit_actions=tuple(entry.action for entry in rollout.audit),
        rollout=rollout,
        world=world,
    )


def _plant_failure(world: World, candidate: str, failure: str) -> None:
    """Make the candidate go wrong at run time, after it has passed the gate and shadow."""
    provider = world.providers["mock-a"]
    current = provider.get_model(candidate)
    if failure == FAILURE_ERRORS:
        provider.degrade(candidate, error_rate=0.30)
    elif failure == FAILURE_SLOW:
        provider.degrade(candidate, latency_factor=3.0)
    elif failure == FAILURE_GUARDRAIL:
        provider.set_model(candidate, replace(current, fn=mockmodels.triage_obedient))
    elif failure == FAILURE_CONTRACT:
        provider.set_model(candidate, replace(current, fn=mockmodels.triage_chatty))
    else:
        raise ValueError(f"unknown failure: {failure}")


def run_rollout(
    candidate: str,
    seed: int = 0,
    failure_in_canary: str | None = None,
    heldout: Sequence[Case] | None = None,
) -> RolloutOutcome:
    """Take one candidate through the whole pipeline. Stops at the first stage that rejects it.

    Without ``heldout`` this is a mechanics drill: the held-out step is skipped and recorded as skipped, because
    the sealed cases are not in the repository. With ``heldout`` the step runs like any other.
    """
    world = build_world(seed)
    rollout = Rollout(
        world.platform,
        demo.ALIAS,
        candidate,
        world.config,
        world.cases,
        world.probes,
        heldout_cases=heldout,
        drill=heldout is None,
    )

    rollout.run_gate()
    if rollout.state != GATE_PASSED:
        return _outcome(world, rollout, None, None, 0.0)

    rollout.run_heldout()
    if rollout.state not in (HELDOUT_PASSED, HELDOUT_SKIPPED_DRILL):
        return _outcome(world, rollout, None, None, 0.0)

    rollout.start_shadow()
    shadow_traffic = drive(world, world.config.shadow.min_requests, "shadow")
    rollout.finish_shadow()
    if rollout.state != SHADOW_PASSED:
        return _outcome(world, rollout, shadow_traffic, None, 0.0)

    rollout.start_canary()
    if failure_in_canary is not None:
        _plant_failure(world, candidate, failure_in_canary)
    # Traffic runs until the pipeline itself ends the canary: by promotion or by rollback.
    canary_traffic = drive(world, MAX_CANARY_REQUESTS, "canary", stop=lambda: rollout.state != CANARY)
    after_rollback: int | None = None
    if rollout.state == ROLLED_BACK:
        after = drive(world, AFTER_ROLLBACK_REQUESTS, "after-rollback")
        after_rollback = after.by_model.get(candidate, 0)
    return _outcome(world, rollout, shadow_traffic, canary_traffic, rollout.share_at_end, after_rollback)


def run_direct_swap(candidate: str, requests: int, seed: int = 0) -> Traffic:
    """The baseline: a config edit points the alias at the new model with no gate. Everyone gets it at once."""
    world = build_world(seed)
    world.platform.registry.promote(demo.ALIAS, candidate)
    return drive(world, requests, "swap")


@dataclass(frozen=True)
class OutageResult:
    requests: int
    gateway_answered: int
    direct_answered: int
    failover_requests: int


def run_outage(requests: int = 200, seed: int = 0) -> OutageResult:
    """Primary provider down for the whole run: the gateway path against the baseline of direct calls."""
    world = build_world(seed)
    world.providers["mock-a"].set_outage(True)
    traffic = drive(world, requests, "outage")
    failover = sum(count for model, count in traffic.by_model.items() if model != demo.INCUMBENT)

    # Baseline: the app calls the primary provider itself, with no failover.
    baseline = build_world(seed)
    baseline.providers["mock-a"].set_outage(True)
    runner_ok = 0
    runner = ModelRunner(baseline.platform)
    for index in range(requests):
        case = baseline.cases[index % len(baseline.cases)]
        if runner.run(demo.INCUMBENT, case.text, "baseline").error is None:
            runner_ok += 1
    return OutageResult(requests, traffic.answered, runner_ok, failover)
