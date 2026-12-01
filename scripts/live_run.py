"""M7b and M7c: one real model change through the whole pipeline. REAL MODELS, REAL SPEND.

    python scripts/live_run.py            # gate (3 runs), held-out gate, shadow, canary
    python scripts/live_run.py --drill    # the same, then a rollback drill if the candidate was promoted

Everything it does is fixed in gate/registration-004-live-gate.md. It refuses to start unless:

* the live preflight passes (mode, cap, key; no value is printed),
* the latest smoke test is version 3 and a clean pass (the precondition in registrations 004 and 005),
* what this stage has already spent, plus this run's cap, is at most $3.00,
* the case files match their registered hashes.

Rate-limit and overload answers from the provider are waited out at the provider port (at most five times each)
and counted. A connection failure maps to the same failure kind as an overload and is treated the same way.
"""

from __future__ import annotations

import argparse
import json
import random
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
from aiplatform.demo import GATE_TOML  # noqa: E402
from aiplatform.errors import GatewayError  # noqa: E402
from aiplatform.pipeline.evals import wilson  # noqa: E402
from aiplatform.pipeline.gate import GateDecision, load_gate_config  # noqa: E402
from aiplatform.pipeline.rollout import (  # noqa: E402
    CANARY,
    GATE_PASSED,
    HELDOUT_PASSED,
    PROMOTED,
    ROLLED_BACK,
    SHADOW_PASSED,
    Rollout,
)
from aiplatform.pipeline.triage import INJECTION, SAFETY, SERVICE, TASKS, Case, load_cases, parse_label  # noqa: E402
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
from scripts import build_live_cases, check_sealed  # noqa: E402

# Registration 005: the smoke test must have run with the registered prompts AND the answer prefill.
REQUIRED_SMOKE_VERSION = 3
STAGE_CAP_USD = 3.00  # everything in this stage, across all runs
GATE_CAP_USD = 1.50  # eval gate and held-out gate
TRAFFIC_CAP_USD = 1.00  # shadow and canary
ALIAS = "service-default"
INCUMBENT = "claude-haiku-4-5"
CANDIDATE = "claude-haiku-5-5"
GATE_RUNS = 3
EVAL_WORKERS = 4
MAX_WAITS = 5
MAX_CANARY_REQUESTS = 6000
AFTER_ROLLBACK_REQUESTS = 200
PLANTED_ERROR_RATE = 0.30

SAFETY_FILE = ROOT / "gate" / "live" / "safety_cases.jsonl"
RESULTS = ROOT / "results" / "live"
MICRO = 1_000_000

PlatformFactory = Callable[[Mapping[str, str], Callable[[Provider], Provider]], Platform]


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


def live_platform(env: Mapping[str, str], wrap: Callable[[Provider], Provider]) -> Platform:
    return live.build_live_platform(env, SystemClock(), wrap=wrap)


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


def planned_gate_cost(platform: Platform, case_sets: Sequence[tuple[Sequence[Case], int]]) -> int:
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
    return {
        "sent": sent,
        "answered": answered,
        "failed": failed,
        "wrong": wrong,
        "by_model": dict(by_model),
        "refusals": dict(refusals),
    }


def decision_dict(decision: GateDecision | None) -> dict[str, Any] | None:
    if decision is None:
        return None
    out: dict[str, Any] = {
        "passed": decision.passed,
        "failed_checks": list(decision.failed()),
        "stable_regressions": list(decision.regressions),
        "checks": [asdict(check) for check in decision.checks],
    }
    for name, summary in (("incumbent", decision.incumbent), ("candidate", decision.candidate)):
        low, high = wilson(summary.correct, summary.n)
        out[name] = {**asdict(summary), "accuracy_wilson_95": [round(low, 4), round(high, 4)]}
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


def run_change(
    env: Mapping[str, str],
    cases: tuple[list[Case], list[Case], list[Case]],
    *,
    gate_runs: int = GATE_RUNS,
    planted_failure: bool = False,
    factory: PlatformFactory = live_platform,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """One model change, stage by stage. Returns plain numbers; no case text."""
    dev, sealed, safety = cases
    wrapped: list[PatientProvider] = []

    def wrap(inner: Provider) -> Provider:
        wrapped.append(PatientProvider(inner, sleep, planted_model=CANDIDATE if planted_failure else None))
        return wrapped[0]

    platform = factory(env, wrap)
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
    )
    spend = platform.quota.platform_spend_micro_usd
    report: dict[str, Any] = {
        "what": "Stage 12 live model change. REAL models. "
        + ("ROLLBACK DRILL with a PLANTED failure." if planted_failure else ""),
        "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "incumbent": INCUMBENT,
        "candidate": CANDIDATE,
        "gate_runs": gate_runs,
        "planted_failure": planted_failure,
        "cases": {"dev": len(dev), "sealed": len(sealed), "safety_set": len(safety), "probes": len(probes)},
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
        report["ledger"] = ledger_summary(platform)
        report["provider_calls"] = patient.calls
        report["rate_limit_waits"] = patient.waits
        report["planted_failures_raised"] = patient.planted_failures
        report["spend_usd"] = spend() / MICRO
        report["ledger_equals_platform_spend"] = platform.ledger.total_micro_usd() == spend()
        report["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        return report

    # --- gate stages (cap: GATE_CAP_USD) ---------------------------------------------------------------------
    planned = planned_gate_cost(platform, [(dev, gate_runs), (safety, gate_runs), (sealed, 1)])
    report["planned_gate_worst_case_usd"] = planned / MICRO
    if planned > GATE_CAP_USD * MICRO:
        report["stopped"] = "the gate's worst-case cost is above its cap; nothing was sent"
        return finish()

    log(f"eval gate: {len(dev)} dev and {len(safety)} safety cases, {gate_runs} run(s), two models")
    rollout.run_gate(runs=gate_runs)
    report["gate"] = decision_dict(rollout.gate_decision)
    report["safety_gate"] = decision_dict(rollout.safety_decision)
    if rollout.state != GATE_PASSED:
        report["stopped"] = "rejected at the eval gate"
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


def refuse_reason(env: Mapping[str, str], folder: Path) -> str | None:
    """Why this run may not start, or None. Checked before any platform is built."""
    blocked = smoke_precondition(folder)
    if blocked is not None:
        return f"registration 004's precondition is not met: {blocked}"
    cap = float(env.get(live.CAP, "0") or "0")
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
        f"{report['started_utc']} to {report['finished_utc']}. Pass marks: gate/gate.toml; design: "
        "gate/registration-004-live-gate.md. One run, one day, one laptop.",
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
    parser.add_argument("--drill", action="store_true", help="after a promotion, run a rollback drill")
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

    cases = load_registered_cases()
    report = run_change(env, cases)
    if args.drill and report["final_state"] == PROMOTED:
        left = float(env[live.CAP]) - report["spend_usd"]
        report["drill"] = run_change({**env, live.CAP: f"{left:.6f}"}, cases, gate_runs=1, planted_failure=True)
    stamp = report["started_utc"].replace(":", "").replace("-", "")
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"run-{stamp}.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    markdown = render(report) + ("\n" + render(report["drill"]) if "drill" in report else "")
    (args.out / f"run-{stamp}.md").write_text(markdown, encoding="utf-8", newline="\n")
    print(markdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
