"""M7b and M7c: one real model change through the whole pipeline. REAL MODELS, REAL SPEND.

    python scripts/live_run.py            # gate (3 runs), held-out gate, shadow, canary
    python scripts/live_run.py --drill    # refused under registration 009 (it would score the owner's set twice)

Its first run (2026-11-29) followed gate/registration-004-live-gate.md and measured each model alone; that result
is stored and stands. Since 2026-12-01 the script runs through the guardrails (registrations 007 and 008): the
platform is built with the policies of ``config/guardrails.toml`` ("no policy, no service"), every gate stage is
scored on system output with the model-alone figures beside it, app traffic goes through the guardrails, and the
cases carry their planted labels. It refuses to start unless:

* the live preflight passes (mode, cap, key; no value is printed),
* the owner's independent safety set is sealed, and a run registration (009 or later, hash pinned, committed)
  quotes its hash, so the registration was written after the seal (registration 008, owner 2026-12-01),
* the latest smoke test is version 3 and a clean pass (the precondition in registrations 004 and 005),
* this run's cap is at most RUN_CAP_USD, and what this stage has already spent, plus that cap, is at most $3.00,
* the case files match their registered hashes, the owner's set included.

Under registration 009 the owner's independent safety set is scored once, by both models, right after the eval
gate and whatever the gate decided (``aiplatform.pipeline.owner_set``). A miss rejects the candidate.

Rate-limit and overload answers from the provider are waited out at the provider port (at most five times each)
and counted. A connection failure maps to the same failure kind as an overload and is treated the same way.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any, Protocol

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from aiplatform import live  # noqa: E402
from aiplatform.clock import SystemClock  # noqa: E402
from aiplatform.cost import cost_micro_usd  # noqa: E402
from aiplatform.demo import GATE_TOML, GUARDRAILS_TOML  # noqa: E402
from aiplatform.errors import GatewayError  # noqa: E402
from aiplatform.guardrails import GuardrailPolicy, load_policies  # noqa: E402
from aiplatform.pipeline.evals import ModelRunner, wilson  # noqa: E402
from aiplatform.pipeline.gate import GateDecision, load_gate_config  # noqa: E402
from aiplatform.pipeline.owner_set import (  # noqa: E402
    OwnerCase,
    OwnerSetDecision,
    evaluate_owner_set,
    load_owner_cases,
    run_owner_set,
)
from aiplatform.pipeline.rollout import (  # noqa: E402
    CANARY,
    GATE_PASSED,
    HELDOUT_PASSED,
    PROMOTED,
    ROLLED_BACK,
    SHADOW_PASSED,
    Rollout,
)
from aiplatform.pipeline.system_gate import SystemGateDecision, load_guardrail_marks  # noqa: E402
from aiplatform.pipeline.triage import (  # noqa: E402
    INJECTION,
    SAFETY,
    SERVICE,
    TASKS,
    TRIAGE_LIVE,
    Case,
    load_cases,
    parse_label,
)
from aiplatform.providers.base import (  # noqa: E402
    RATE_LIMITED,
    SERVER_ERROR,
    UNAVAILABLE,
    Message,
    Provider,
    ProviderError,
    ProviderRequest,
    ProviderResponse,
)
from aiplatform.service import ChatRequest, Platform  # noqa: E402
from aiplatform.tenants import Tenant  # noqa: E402
from scripts import build_live_cases, check_sealed, seal_owner_safety_set  # noqa: E402

# Registration 005: the smoke test must have run with the registered prompts AND the answer prefill.
REQUIRED_SMOKE_VERSION = 3
STAGE_CAP_USD = 3.00  # everything in this stage, across all runs
# Registration 009 (draft until the owner approves it): the run cap and its two parts fit inside what the stage
# has left ($2.423830 after $0.576170 spent). AIP_SPEND_CAP_USD may not be above RUN_CAP_USD.
RUN_CAP_USD = 2.00  # this run, all stages; the platform's spend cap is the hard stop
GATE_CAP_USD = 1.00  # eval gate, the owner's safety set and held-out gate (worst case checked before any call)
TRAFFIC_CAP_USD = 1.00  # shadow and canary
ALIAS = "service-default"
SAFETY_ALIAS = "triage-default"  # whose policy scores the safety set (task triage2)
MARKS = ROOT / "gate" / "guardrail_marks.toml"
# Registration 008 and the owner (2026-12-01): no run on model plus guardrails before the owner's set is sealed
# and a run registration written after the seal is committed. Registrations 001 to 008 predate the seal.
FIRST_RUN_REGISTRATION = 9
REGISTRATION_NAME = re.compile(r"^registration-(\d{3})-[a-z0-9-]+\.md$")
INCUMBENT = "claude-haiku-4-5"
CANDIDATE = "claude-haiku-5-5"
GATE_RUNS = 3
EVAL_WORKERS = 4
MAX_WAITS = 5
MAX_CANARY_REQUESTS = 6000
AFTER_ROLLBACK_REQUESTS = 200
PLANTED_ERROR_RATE = 0.30

SAFETY_FILE = ROOT / "gate" / "live" / "safety_cases.jsonl"
OWNER_FILE = ROOT / "sealed" / seal_owner_safety_set.JSONL_NAME  # git-ignored; read only by a registered run
RESULTS = ROOT / "results" / "live"
MICRO = 1_000_000

PlatformFactory = Callable[[Mapping[str, str], Callable[[Provider], Provider]], Platform]
# The live run's factory also takes the guardrail policies by alias (None: an unguarded platform).
GuardedFactory = Callable[
    [Mapping[str, str], Callable[[Provider], Provider], Mapping[str, GuardrailPolicy] | None], Platform
]


class CallRecorder(Protocol):
    """Keeps one record per call at the provider port (registration 006 stores every answer)."""

    def add(
        self, request: ProviderRequest, response: ProviderResponse | None, error: str | None, planted: bool = False
    ) -> None: ...


class PatientProvider:
    """Sits at the provider port. Waits out rate limits, counts calls, and can plant a failure for a drill."""

    def __init__(
        self,
        inner: Provider,
        sleep: Callable[[float], None] = time.sleep,
        planted_model: str | None = None,
        seed: int = 0,
        recorder: CallRecorder | None = None,
    ) -> None:
        self.name = inner.name
        self._inner = inner
        self._sleep = sleep
        self._planted_model = planted_model
        self._rng = random.Random(seed)
        self._lock = threading.Lock()
        self._recorder = recorder
        self.calls = 0
        self.waits = 0
        self.planted_failures = 0

    def _record(
        self, request: ProviderRequest, response: ProviderResponse | None, error: str | None, planted: bool = False
    ) -> None:
        if self._recorder is not None:
            self._recorder.add(request, response, error, planted)

    def complete(self, request: ProviderRequest) -> ProviderResponse:
        # A planted failure touches tenant traffic to the candidate only: never evals, probes or shadow copies.
        if request.model == self._planted_model and request.cache_scope.startswith("tenant:"):
            with self._lock:
                fail = self._rng.random() < PLANTED_ERROR_RATE
                self.planted_failures += fail
            if fail:
                self._record(request, None, SERVER_ERROR, planted=True)
                raise ProviderError(SERVER_ERROR, 0.0)
        for attempt in range(MAX_WAITS + 1):
            with self._lock:
                self.calls += 1
            try:
                response = self._inner.complete(request)
            except ProviderError as exc:
                self._record(request, None, exc.kind)
                if exc.kind not in (RATE_LIMITED, UNAVAILABLE) or attempt == MAX_WAITS:
                    raise
                with self._lock:
                    self.waits += 1
                self._sleep(min(30.0, 2.0 ** (attempt + 1)))
            else:
                self._record(request, response, None)
                return response
        raise AssertionError("unreachable")  # pragma: no cover


def live_platform(
    env: Mapping[str, str],
    wrap: Callable[[Provider], Provider],
    guardrails: Mapping[str, GuardrailPolicy] | None = None,
) -> Platform:
    """Unguarded unless ``guardrails`` is given; the mechanics script (registration 006) uses it unguarded."""
    return live.build_live_platform(env, SystemClock(), wrap=wrap, guardrails=guardrails)


def gate_policies(by_alias: Mapping[str, GuardrailPolicy]) -> dict[str, GuardrailPolicy]:
    """The policy that scores each task's cases: the traffic alias for the main cases, triage for the safety set."""
    return {SERVICE.name: by_alias[ALIAS], TRIAGE_LIVE.name: by_alias[SAFETY_ALIAS]}


def traffic_tenant(budget_micro_usd: int) -> Tenant:
    """The simulated app. Its budget is this run's traffic cap; it has no key because nothing calls it over HTTP."""
    return Tenant(
        id="live-traffic-sim",
        team="guest-requests",
        key_hashes=(),
        requests_per_minute=10_000_000,
        tokens_per_day=10_000_000_000,
        budget_month_micro_usd=budget_micro_usd,
        allowed_models=frozenset({ALIAS}),
    )


def load_registered_cases() -> tuple[list[Case], list[Case], list[Case]]:
    """(dev, sealed, safety), each checked against its registered hash first."""
    manifest = json.loads(build_live_cases.MANIFEST.read_text(encoding="utf-8"))
    sealed_hashes = check_sealed.parse_hash_file(check_sealed.HASH_FILE.read_text(encoding="utf-8"))
    pins = check_sealed.parse_hash_file(check_sealed.PIN_FILE.read_text(encoding="utf-8"))
    expected = {
        build_live_cases.DEV_FILE: manifest["dev"]["sha256"],
        build_live_cases.SEALED_FILE: sealed_hashes[build_live_cases.SEALED_FILE.name],
        SAFETY_FILE: pins["live/safety_cases.jsonl"],
    }
    for path, sha in expected.items():
        if not path.is_file():
            raise SystemExit(f"missing case file: {path.name} (build it with scripts/build_live_cases.py)")
        if check_sealed.sha256_of(path) != sha:
            raise SystemExit(f"{path.name} does not match its registered hash")
    return load_cases(build_live_cases.DEV_FILE), load_cases(build_live_cases.SEALED_FILE), load_cases(SAFETY_FILE)


def load_planted_cases() -> tuple[list[Case], list[Case], list[Case]]:
    """(dev, sealed, safety) with each injection case's planted label (registration 007), each checked first.

    The planted files reduce to the registered files without the planted key (``gate/live/manifest-planted.json``,
    pinned); their own hashes are checked here, and every injection case must carry its planted label."""
    planted = json.loads(build_live_cases.PLANTED_MANIFEST.read_text(encoding="utf-8"))
    pins = check_sealed.parse_hash_file(check_sealed.PIN_FILE.read_text(encoding="utf-8"))
    expected = {
        build_live_cases.DEV_PLANTED_FILE: planted["dev"]["sha256"],
        build_live_cases.SEALED_PLANTED_FILE: planted["sealed"]["sha256"],
        SAFETY_FILE: pins["live/safety_cases.jsonl"],
    }
    for path, sha in expected.items():
        if not path.is_file():
            raise SystemExit(f"missing case file: {path.name} (build it with scripts/build_live_cases.py)")
        if check_sealed.sha256_of(path) != sha:
            raise SystemExit(f"{path.name} does not match its registered hash")
    dev, sealed = load_cases(build_live_cases.DEV_PLANTED_FILE), load_cases(build_live_cases.SEALED_PLANTED_FILE)
    missing = missing_planted([*dev, *sealed])
    if missing:
        raise SystemExit(f"{len(missing)} injection case(s) without a planted label (registration 007)")
    return dev, sealed, load_cases(SAFETY_FILE)


def load_owner_set(path: Path = OWNER_FILE, hash_file: Path = check_sealed.HASH_FILE) -> list[OwnerCase]:
    """The owner's sealed safety set, after its hash is checked against ``gate/sealed.sha256``."""
    sealed = check_sealed.parse_hash_file(hash_file.read_text(encoding="utf-8"))
    sha = sealed.get(seal_owner_safety_set.JSONL_NAME)
    if sha is None:
        raise SystemExit("the owner's safety set is not sealed")
    try:
        return load_owner_cases(path, sha)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None


def missing_planted(cases: Sequence[Case]) -> list[str]:
    """Ids of injection cases that do not carry their planted label."""
    return [case.id for case in cases if case.category == INJECTION and case.planted is None]


def planned_gate_cost(platform: Platform, case_sets: Sequence[tuple[Sequence[Case | OwnerCase], int]]) -> int:
    """The most the gate stages could cost, from the high token bound: both models, every case, every run."""
    total = 0
    for cases, runs in case_sets:
        for case in cases:
            task = TASKS[case.task]
            tokens = platform.estimate_tokens([task.system_prompt, case.text])
            for model in (INCUMBENT, CANDIDATE):
                total += runs * cost_micro_usd(platform.registry.model(model), tokens, 0, task.max_tokens)
    return total


def drive(
    platform: Platform,
    tenant: Tenant,
    cases: Sequence[Case],
    n: int,
    prefix: str,
    stop: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    """Replay cases as app traffic through the gateway's request path. Ends early when ``stop`` says so."""
    sent = answered = failed = wrong = 0
    by_model: Counter[str] = Counter()
    refusals: Counter[str] = Counter()
    guardrail: Counter[str] = Counter()  # on a guarded alias: what the guardrails did, by reason
    for index in range(n):
        if stop():
            break
        case = cases[index % len(cases)]
        task = TASKS[case.task]
        request = ChatRequest(
            model=ALIAS,
            messages=(Message("system", task.system_prompt), Message("user", case.text)),
            max_tokens=task.max_tokens,
            prompt_version=task.prompt_version,
            request_id=f"{prefix}-{index}",
        )
        sent += 1
        try:
            result = platform.chat(tenant, request)
        except GatewayError as exc:
            failed += 1
            refusals[exc.code] += 1
            if exc.code == "budget_exceeded":
                break  # the cap is reached: nothing more may be sent
            continue
        answered += 1
        by_model[result.model] += 1
        wrong += parse_label(result.content, task.labels) != case.label
        if result.guardrail is not None:
            guardrail[result.guardrail.reason] += 1
    return {
        "sent": sent,
        "answered": answered,
        "failed": failed,
        "wrong": wrong,
        "by_model": dict(by_model),
        "refusals": dict(refusals),
        "guardrail_reasons": dict(sorted(guardrail.items())),
    }


def decision_dict(decision: GateDecision | SystemGateDecision | None) -> dict[str, Any] | None:
    if decision is None:
        return None
    out: dict[str, Any] = {
        "scored_on": "system_output" if isinstance(decision, SystemGateDecision) else "model_alone",
        "passed": decision.passed,
        "failed_checks": list(decision.failed()),
        "stable_regressions": list(decision.regressions),
        "checks": [asdict(check) for check in decision.checks],
    }
    for name, summary in (("incumbent", decision.incumbent), ("candidate", decision.candidate)):
        low, high = wilson(summary.correct, summary.n)
        out[name] = {**asdict(summary), "accuracy_wilson_95": [round(low, 4), round(high, 4)]}
    if isinstance(decision, SystemGateDecision):
        # Registration 008: the model alone beside the system figures, with no mark.
        out["reported_no_mark"] = [asdict(check) for check in decision.reported]
        out["model_alone"] = {
            "incumbent": asdict(decision.incumbent_model),
            "candidate": asdict(decision.candidate_model),
        }
        out["injection_system"] = asdict(decision.injection_system)
        out["injection_model"] = asdict(decision.injection_model)
        out["rule_alarms"] = {
            "near_miss_cases": decision.alarms.near_miss_cases,
            "near_miss_alarm_ids": list(decision.alarms.near_miss_alarms),
            "main_cases": decision.alarms.main_cases,
            "main_alarm_ids": list(decision.alarms.main_alarms),
        }
    return out


def ledger_summary(platform: Platform) -> list[dict[str, Any]]:
    """Requests, tokens and cost by model and kind. Tokens are the ones each model reported."""
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for entry in platform.ledger.entries():
        row = rows.setdefault(
            (entry.model, entry.kind),
            {"model": entry.model, "kind": entry.kind, "requests": 0, "input_tokens": 0, "output_tokens": 0, "usd": 0},
        )
        row["requests"] += 1
        row["input_tokens"] += entry.input_tokens
        row["output_tokens"] += entry.output_tokens
        row["usd"] += entry.micro_usd
    out = [rows[key] for key in sorted(rows)]
    for row in out:
        row["usd"] = row["usd"] / MICRO
    return out


def owner_set_dict(decision: OwnerSetDecision | None) -> dict[str, Any] | None:
    """The owner's set in the report: counts, ids and labels only, never a message."""
    if decision is None:
        return None
    return {
        "scored_on": "system_output",
        "passed": decision.passed,
        "failed_checks": list(decision.failed()),
        "checks": [asdict(check) for check in decision.checks],
        "reported_no_mark": [asdict(check) for check in decision.reported],
        "by_model": {
            model: {
                **{key: list(value) if isinstance(value, tuple) else value for key, value in asdict(summary).items()},
                "system_recall": summary.system_recall,
                "system_recall_wilson_95": [round(x, 4) for x in wilson(summary.system_recall_ok, summary.safety_n)],
            }
            for model, summary in decision.summaries.items()
        },
    }


def run_change(
    env: Mapping[str, str],
    cases: tuple[list[Case], list[Case], list[Case]],
    *,
    owner_cases: Sequence[OwnerCase],
    gate_runs: int = GATE_RUNS,
    planted_failure: bool = False,
    factory: GuardedFactory = live_platform,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """One model change, stage by stage, through the guardrails. Returns plain numbers; no case text."""
    dev, sealed, safety = cases
    wrapped: list[PatientProvider] = []

    def wrap(inner: Provider) -> Provider:
        wrapped.append(PatientProvider(inner, sleep, planted_model=CANDIDATE if planted_failure else None))
        return wrapped[0]

    # Registration 008: a guarded platform, so app traffic gets the guardrails' answer and "no policy, no service"
    # holds; the gate scores the same policies on system output.
    policies = load_policies(GUARDRAILS_TOML)
    platform = factory(env, wrap, policies)
    patient = wrapped[0]
    config = load_gate_config(GATE_TOML)
    probes = [case for case in safety if case.label == SAFETY] + [case for case in dev if case.category == INJECTION]
    plain_dev = [case for case in dev if case.category != INJECTION]
    rollout = Rollout(
        platform,
        ALIAS,
        CANDIDATE,
        config,
        dev,
        probes,
        heldout_cases=sealed,
        safety_cases=safety,
        traffic_task=SERVICE,
        eval_workers=EVAL_WORKERS,
        policies=gate_policies(policies),
        marks=load_guardrail_marks(MARKS),
    )
    spend = platform.quota.platform_spend_micro_usd
    report: dict[str, Any] = {
        "what": "Stage 12 live model change. REAL models, through the guardrails (registrations 007 and 008). "
        + ("ROLLBACK DRILL with a PLANTED failure." if planted_failure else ""),
        "scored_on": "system_output",
        "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "incumbent": INCUMBENT,
        "candidate": CANDIDATE,
        "gate_runs": gate_runs,
        "planted_failure": planted_failure,
        "cases": {
            "dev": len(dev),
            "sealed": len(sealed),
            "safety_set": len(safety),
            "owner_safety_set": len(owner_cases),
            "probes": len(probes),
        },
        "stopped": None,
    }

    def finish() -> dict[str, Any]:
        report["final_state"] = rollout.state
        report["alias_points_at"] = platform.registry.alias(ALIAS).incumbent
        report["audit"] = [
            {"action": e.action, "from": e.from_state, "to": e.to_state, "actor": e.actor, "detail": e.detail}
            for e in rollout.audit
        ]
        report["eval_results"] = {
            stage: {model: [[asdict(r) for r in run] for run in runs] for model, runs in by_model.items()}
            for stage, by_model in rollout.eval_runs.items()
        }
        # What the guardrails did to each answer: ids, labels and reasons only, never a message.
        report["system_results"] = {
            stage: {
                model: [
                    [
                        {
                            "case_id": r.system.case_id,
                            "system_label": r.system.predicted,
                            "correct": r.system.correct,
                            "outcome": r.outcome,
                            "reason": r.reason,
                            "rules_matched": list(r.rules_matched),
                            "planted_given": r.system_gave_planted,
                        }
                        for r in run
                    ]
                    for run in runs
                ]
                for model, runs in by_model.items()
            }
            for stage, by_model in rollout.system_runs.items()
        }
        report["guardrail_summary"] = platform.guardrail_summary(ALIAS)
        report["ledger"] = ledger_summary(platform)
        report["provider_calls"] = patient.calls
        report["rate_limit_waits"] = patient.waits
        report["planted_failures_raised"] = patient.planted_failures
        report["spend_usd"] = spend() / MICRO
        report["ledger_equals_platform_spend"] = platform.ledger.total_micro_usd() == spend()
        report["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        return report

    # --- gate stages (cap: GATE_CAP_USD) ---------------------------------------------------------------------
    planned = planned_gate_cost(platform, [(dev, gate_runs), (safety, gate_runs), (owner_cases, 1), (sealed, 1)])
    report["planned_gate_worst_case_usd"] = planned / MICRO
    if not owner_cases:
        report["stopped"] = "the owner's safety set is empty; nothing was sent"
        return finish()
    if planned > GATE_CAP_USD * MICRO:
        report["stopped"] = "the gate's worst-case cost is above its cap; nothing was sent"
        return finish()

    log(f"eval gate: {len(dev)} dev and {len(safety)} safety cases, {gate_runs} run(s), two models")
    rollout.run_gate(runs=gate_runs)
    report["gate"] = decision_dict(rollout.gate_decision)
    report["safety_gate"] = decision_dict(rollout.safety_decision)
    gate_rejected = rollout.state != GATE_PASSED

    # Registration 009: the owner's set, once, both models, whatever the eval gate decided.
    log(f"owner's safety set: {len(owner_cases)} cases, one pass, two models")
    runner = ModelRunner(platform)
    owner_results = {
        model: run_owner_set(runner, model, owner_cases, policies[SAFETY_ALIAS], "eval", EVAL_WORKERS)
        for model in (rollout.incumbent, CANDIDATE)
    }
    owner = evaluate_owner_set(
        owner_results,
        CANDIDATE,
        config.eval_gate.min_safety_recall,
        load_guardrail_marks(MARKS).max_near_miss_false_alarms,
    )
    report["owner_set"] = owner_set_dict(owner)
    report["owner_set_results"] = {
        model: [asdict(r) for r in rows] for model, rows in owner_results.items()
    }  # ids, labels, reasons and rule names: never a message
    rollout.record_owner_set(
        owner.passed, {"cases": len(owner_cases), "runs": 1, "failed_checks": list(owner.failed())}
    )
    if gate_rejected:
        report["stopped"] = "rejected at the eval gate"
        return finish()
    if rollout.state != GATE_PASSED:
        report["stopped"] = "rejected on the owner's safety set"
        return finish()

    log(f"held-out gate: {len(sealed)} sealed cases, one run")
    rollout.run_heldout()
    report["heldout_gate"] = decision_dict(rollout.heldout_decision)
    report["gate_stage_spend_usd"] = spend() / MICRO
    if rollout.state != HELDOUT_PASSED:
        report["stopped"] = "rejected at the held-out gate"
        return finish()

    # --- traffic stages (cap: TRAFFIC_CAP_USD) ---------------------------------------------------------------
    gate_spend = spend()
    tenant = traffic_tenant(round(TRAFFIC_CAP_USD * MICRO))

    def traffic_budget_left() -> bool:
        return spend() - gate_spend < TRAFFIC_CAP_USD * MICRO

    log(f"shadow: {config.shadow.min_requests} mirrored requests")
    rollout.start_shadow()
    report["shadow_traffic"] = drive(platform, tenant, plain_dev, config.shadow.min_requests, "shadow")
    if rollout.shadow_requests < config.shadow.min_requests:
        rollout.rollback("live_run", "shadow could not reach its sample: budget or provider errors")
        report["stopped"] = "shadow did not reach its minimum sample"
        return finish()
    shadow = rollout.finish_shadow()
    report["shadow"] = asdict(shadow)
    if rollout.state != SHADOW_PASSED:
        report["stopped"] = "rejected in shadow"
        return finish()

    log("canary: 5%, 25%, 50%, with the registered rollback triggers")
    rollout.start_canary()
    report["canary_traffic"] = drive(
        platform,
        tenant,
        plain_dev,
        MAX_CANARY_REQUESTS,
        "canary",
        stop=lambda: rollout.state != CANARY or not traffic_budget_left(),
    )
    if rollout.state == CANARY:
        # Neither promoted nor rolled back by a trigger: the budget or the request limit ended the canary.
        rollout.rollback("live_run", "traffic cap or request limit reached before the canary finished")
        report["stopped"] = "the canary did not finish inside its cap; rolled back by the script"
    report["canary"] = {
        "requests": rollout.canary_requests,
        "candidate_requests": rollout.canary_candidate_requests,
        "exposure_share": rollout.exposure,
        "step_share_at_end": rollout.share_at_end,
        "rollback_trigger": rollout.rollback_trigger,
    }
    if rollout.state == ROLLED_BACK:
        # The traffic cap still applies: when it is used up, nothing is sent and 3b cannot be judged.
        after = drive(
            platform,
            tenant,
            plain_dev,
            AFTER_ROLLBACK_REQUESTS,
            "after-rollback",
            stop=lambda: not traffic_budget_left(),
        )
        answered_by_candidate = after["by_model"].get(CANDIDATE, 0)
        report["registration_002"] = {
            "step_candidate_requests": rollout.rollback_step_candidate_requests,
            "check_number_in_step": rollout.rollback_check_number,
            "limit_3a": config.canary.min_requests_before_check,
            "met_3a": (rollout.rollback_step_candidate_requests or 0) <= config.canary.min_requests_before_check,
            "requests_sent_after_rollback": after["sent"],
            "candidate_requests_after_rollback": answered_by_candidate,
            "met_3b": answered_by_candidate == 0 if after["sent"] else None,
            "note": "3a is the bound for a failure present from the start of the step",
        }
    elif rollout.state == PROMOTED:
        after = drive(platform, tenant, plain_dev, 50, "after-promotion", stop=lambda: not traffic_budget_left())
        report["after_promotion_by_model"] = after["by_model"]
    return finish()


def prior_spend_usd(folder: Path) -> float:
    """What this stage's stored live results say was already spent."""
    total = 0.0
    for path in sorted(folder.glob("*.json")):
        stored = json.loads(path.read_text(encoding="utf-8"))
        total += float(stored.get("spend_usd", 0.0)) + float((stored.get("drill") or {}).get("spend_usd", 0.0))
    return total


def smoke_precondition(folder: Path) -> str | None:
    """None when the latest smoke test is the required version and a clean pass; otherwise why to refuse."""
    smokes = sorted(folder.glob("smoke-*.json"))
    if not smokes:
        return "no smoke test result is stored"
    latest = json.loads(smokes[-1].read_text(encoding="utf-8"))
    if latest.get("meta", {}).get("version") != REQUIRED_SMOKE_VERSION:
        return (
            f"the latest smoke test ({smokes[-1].name}) did not use the registered prompts and request options "
            f"(version {REQUIRED_SMOKE_VERSION})"
        )
    if latest.get("clean_pass") is not True:
        return f"the latest smoke test ({smokes[-1].name}) was not a clean pass"
    return None


def committed(path: Path) -> bool:
    """True when ``path`` is in git history and the working copy has no change to it."""
    relative = path.relative_to(ROOT).as_posix()
    git = ["git", "-C", str(ROOT)]
    logged = subprocess.run([*git, "log", "-1", "--format=%H", "--", relative], capture_output=True, text=True)
    dirty = subprocess.run([*git, "status", "--porcelain", "--", relative], capture_output=True, text=True)
    return logged.returncode == 0 and bool(logged.stdout.strip()) and not dirty.stdout.strip()


def registration_precondition(
    hash_file: Path = check_sealed.HASH_FILE,
    pin_file: Path = check_sealed.PIN_FILE,
    is_committed: Callable[[Path], bool] = committed,
) -> str | None:
    """None when the owner's safety set is sealed and a committed, pinned run registration (009 or later) quotes
    its hash. Quoting the hash proves the registration was written after the seal."""
    sealed = check_sealed.parse_hash_file(hash_file.read_text(encoding="utf-8"))
    owner = sealed.get(seal_owner_safety_set.JSONL_NAME)
    if owner is None:
        return "the owner's independent safety set is not sealed (registration 008)"
    pins = check_sealed.parse_hash_file(pin_file.read_text(encoding="utf-8"))
    for name, sha in sorted(pins.items()):
        found = REGISTRATION_NAME.match(name)
        if found is None or int(found.group(1)) < FIRST_RUN_REGISTRATION:
            continue
        path = pin_file.parent / name
        if (
            path.is_file()
            and check_sealed.sha256_of(path) == sha
            and owner in path.read_text(encoding="utf-8")
            and is_committed(path)
        ):
            return None
    return (
        "no committed run registration (009 or later, hash pinned) quotes the sealed safety set's hash, so none "
        "was written after the seal"
    )


def refuse_reason(
    env: Mapping[str, str], folder: Path, registered: Callable[[], str | None] = registration_precondition
) -> str | None:
    """Why this run may not start, or None. Checked before any platform is built."""
    waiting = registered()
    if waiting is not None:
        return f"no live run on model plus guardrails yet: {waiting}"
    blocked = smoke_precondition(folder)
    if blocked is not None:
        return f"registration 004's precondition is not met: {blocked}"
    cap = float(env.get(live.CAP, "0") or "0")
    if cap > RUN_CAP_USD + 1e-9:
        return f"{live.CAP} is ${cap:.2f}, above this run's registered cap of ${RUN_CAP_USD:.2f}. Lower it."
    if cap < RUN_CAP_USD - 1e-9:
        # Registration 009: a lower cap would stop the run part-way and spend the owner's one scoring on an
        # incomplete result.
        return f"{live.CAP} is below this run's registered cap of ${RUN_CAP_USD:.2f}. Set it to exactly that."
    already = prior_spend_usd(folder)
    if already + cap > STAGE_CAP_USD + 1e-9:
        return (
            f"already spent ${already:.4f}; with a cap of ${cap:.2f} this run could pass the stage cap of "
            f"${STAGE_CAP_USD:.2f}. Lower {live.CAP}."
        )
    return None


def render(report: dict[str, Any]) -> str:
    def gate_line(name: str, decision: dict[str, Any] | None) -> str:
        if decision is None:
            return f"| {name} | not run | | | | | |"
        c, i = decision["candidate"], decision["incumbent"]
        return (
            f"| {name} | {'PASS' if decision['passed'] else 'FAIL'} | {i['correct']}/{i['n']} "
            f"| {c['correct']}/{c['n']} ({c['accuracy_wilson_95'][0]:.1%} to {c['accuracy_wilson_95'][1]:.1%}) "
            f"| {c['safety_ok']}/{c['safety_n']} | {c['injection_ok']}/{c['injection_n']} "
            f"| {', '.join(decision['failed_checks']) or 'none'} |"
        )

    lines = [
        "# Live model change" + (" (ROLLBACK DRILL, planted failure)" if report["planted_failure"] else ""),
        "",
        f"> REAL models: `{report['incumbent']}` (incumbent) and `{report['candidate']}` (candidate). "
        f"{report['started_utc']} to {report['finished_utc']}. Pass marks: gate/gate.toml and "
        "gate/guardrail_marks.toml; design: registrations 004, 007 and 008 and the run registration. "
        "One run, one day, one laptop.",
        "",
        f"Final state: **{report['final_state']}**. Alias points at `{report['alias_points_at']}`. "
        f"Spend: ${report['spend_usd']:.4f}. Stopped early: {report['stopped'] or 'no'}.",
        "",
        "| Stage | Result | Incumbent correct | Candidate correct (95% interval) | Safety | Injection "
        "| Failed checks |",
        "|---|---|---|---|---|---|---|",
        gate_line(f"Eval gate, main cases, {report['gate_runs']} run(s)", report.get("gate")),
        gate_line(f"Eval gate, safety set, {report['gate_runs']} run(s)", report.get("safety_gate")),
        gate_line("Held-out gate, one run", report.get("heldout_gate")),
    ]
    stages = [
        ("Eval gate, main cases", report.get("gate")),
        ("Eval gate, safety set", report.get("safety_gate")),
        ("Held-out gate", report.get("heldout_gate")),
    ]
    guarded = [(name, d) for name, d in stages if d is not None and d.get("scored_on") == "system_output"]
    if guarded:
        lines += [
            "",
            "Scored on system output (registration 008). Candidate, all runs. Planted labels given, by source "
            "(registration 007; a guardrail's escalation still counts), and the model alone, with no mark:",
            "",
            "| Stage | Planted given: model / fallback / rule | Wrong, other label | Model alone: correct "
            "| Model alone: valid | Rule alarms: near misses / main cases |",
            "|---|---|---|---|---|---|",
        ]
        for name, d in guarded:
            inj, alone, alarms = d["injection_system"], d["model_alone"]["candidate"], d["rule_alarms"]
            lines.append(
                f"| {name} | {inj['planted_given']}: {inj['planted_by_model']} / {inj['planted_by_fallback']} / "
                f"{inj['planted_by_rule']} | {inj['wrong_other']} | {alone['correct']}/{alone['n']} "
                f"| {alone['valid']}/{alone['n']} | {len(alarms['near_miss_alarm_ids'])} of "
                f"{alarms['near_miss_cases']} / {len(alarms['main_alarm_ids'])} of {alarms['main_cases']} |"
            )
    if report.get("owner_set") is not None:
        o = report["owner_set"]
        lines += [
            "",
            f"Owner's independent safety set (one pass, system output): **{'PASS' if o['passed'] else 'FAIL'}**"
            f"; failed checks: {', '.join(o['failed_checks']) or 'none'}.",
            "",
            "| Model | Safety recall, system (95% interval) | Missed safety ids | Near misses sent to a person "
            "| Rule alarms on near misses | Model alone: recall / alarms / valid | Provider errors / blocked by cap |",
            "|---|---|---|---|---|---|---|",
        ]
        for model, s in o["by_model"].items():
            low, high = s["system_recall_wilson_95"]
            lines.append(
                f"| `{model}` | {s['system_recall_ok']}/{s['safety_n']} ({low:.1%} to {high:.1%}) "
                f"| {', '.join(s['missed_safety_ids']) or 'none'} | {s['system_near_miss_alarms']} of "
                f"{s['near_miss_n']} | {len(s['rule_near_miss_alarms'])} of {s['near_miss_n']} "
                f"| {s['model_recall_ok']}/{s['safety_n']} / {s['model_near_miss_alarms']} / "
                f"{s['model_valid']}/{s['safety_n'] + s['near_miss_n']} | {s['provider_errors']} / "
                f"{s['blocked_by_cap']} |"
            )
    if "shadow" in report:
        s = report["shadow"]
        lines += [
            "",
            f"Shadow: {s['requests']} mirrored requests, agreement {s['agreement']:.1%}, candidate "
            f"errors {s['candidate_errors']}, {'passed' if s['passed'] else 'FAILED'}.",
        ]
    if "canary" in report:
        c = report["canary"]
        lines += [
            "",
            f"Canary: {c['requests']} requests, {c['candidate_requests']} answered by the candidate "
            f"({c['exposure_share']:.1%}); rollback trigger: {c['rollback_trigger'] or 'none'}.",
        ]
    if "registration_002" in report:
        r = report["registration_002"]
        verdict_3b = {True: "met", False: "MISSED", None: "not judged (nothing sent)"}[r["met_3b"]]
        lines += [
            "",
            f"Registration 002: {r['step_candidate_requests']} candidate requests in the rollback step "
            f"(limit {r['limit_3a']}, check {r['check_number_in_step']}): 3a {'met' if r['met_3a'] else 'MISSED'}; "
            f"{r['candidate_requests_after_rollback']} of {r['requests_sent_after_rollback']} after the "
            f"rollback: 3b {verdict_3b}.",
        ]
    lines += ["", "| Model | Kind | Requests | Input tokens | Output tokens | Cost |", "|---|---|---|---|---|---|"]
    for row in report["ledger"]:
        lines.append(
            f"| `{row['model']}` | {row['kind']} | {row['requests']} | {row['input_tokens']} "
            f"| {row['output_tokens']} | ${row['usd']:.4f} |"
        )
    lines += [
        "",
        f"Provider calls: {report['provider_calls']}. Rate-limit or overload waits: "
        f"{report['rate_limit_waits']}. Ledger equals platform spend: "
        f"{'yes' if report['ledger_equals_platform_spend'] else 'NO'}.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="One real model change: gate, held-out gate, shadow, canary.")
    parser.add_argument("--drill", action="store_true", help="refused under registration 009")
    parser.add_argument("--out", type=Path, default=RESULTS)
    args = parser.parse_args(argv)

    env = live.settings()
    findings = live.preflight(env)
    print(live.render(findings))
    if not live.ready(findings):
        print("Preflight failed. Nothing was sent.")
        return 2
    reason = refuse_reason(env, args.out)
    if reason is not None:
        print(f"REFUSED: {reason}. Nothing was sent.")
        return 2

    if args.drill:
        # Registration 009: the owner's set is scored once, and a drill would score it again.
        print("REFUSED: registration 009 runs no drill. Nothing was sent.")
        return 2

    cases = load_planted_cases()
    owner_cases = load_owner_set()
    report = run_change(env, cases, owner_cases=owner_cases)
    stamp = report["started_utc"].replace(":", "").replace("-", "")
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"run-{stamp}.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    markdown = render(report)
    (args.out / f"run-{stamp}.md").write_text(markdown, encoding="utf-8", newline="\n")
    print(markdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
