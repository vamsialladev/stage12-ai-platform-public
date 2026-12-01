"""Registration 006: a mechanics run with real traffic. REAL MODELS, REAL SPEND.

MECHANICS TEST, NOT A PROMOTION DECISION. The live gate rejected the candidate and that result stands. This run
exercises shadow, canary and automatic rollback, stores every answer, and measures latency two ways.

    python scripts/live_mechanics.py

Everything it does is fixed in gate/registration-006-mechanics-run.md. It refuses to start unless the live
preflight passes, the latest smoke test is a clean pass, the registration is committed and matches its pin, the
cap for this process is at most $0.75, and the stage cap of $3.00 holds.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from aiplatform import live  # noqa: E402
from aiplatform.demo import GATE_TOML  # noqa: E402
from aiplatform.pipeline.evals import BLOCKED_BY_CAP, ModelRunner, percentile, run_eval  # noqa: E402
from aiplatform.pipeline.gate import GateConfig, load_gate_config  # noqa: E402
from aiplatform.pipeline.rollout import CANARY, ROLLED_BACK, SHADOW_PASSED, Rollout  # noqa: E402
from aiplatform.pipeline.triage import INJECTION, SAFETY, SERVICE, TASKS, Case, load_cases, parse_label  # noqa: E402
from aiplatform.providers.base import Provider, ProviderRequest, ProviderResponse  # noqa: E402
from aiplatform.redact import redact  # noqa: E402
from aiplatform.service import Platform  # noqa: E402
from scripts import build_live_cases, check_sealed, live_run  # noqa: E402
from scripts.live_run import ALIAS, CANDIDATE, INCUMBENT, MICRO, PatientProvider  # noqa: E402
from scripts.live_smoke import shape  # noqa: E402

LABEL = "MECHANICS TEST, NOT A PROMOTION DECISION"
REGISTRATION = "gate/registration-006-mechanics-run.md"
REGISTRATION_FILE = ROOT / REGISTRATION
RUN_CAP_USD = 0.75  # this run, all four parts
TRAFFIC_CAP_USD = 0.20  # tenant traffic in each rollout
SAFETY_RUNS = 3
WORKERS = 4
SELF_HARM_CASE = "ls25"
ACTOR = "live_mechanics"
FULL_ANSWERS = ROOT / "data" / "live"  # git-ignored

PlatformFactory = live_run.PlatformFactory


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class AnswerLog:
    """One record per call at the provider port: which part of the run, which case, and what came back.

    A record never holds the message. The case is found by a hash of the message text.
    """

    def __init__(self, cases: Sequence[Case], secrets: Sequence[str]) -> None:
        self._ids: dict[str, str] = {}
        for case in cases:
            digest = text_hash(case.text)
            self._ids[digest] = f"{self._ids[digest]}|{case.id}" if digest in self._ids else case.id
        self._secrets = tuple(secrets)
        self._lock = threading.Lock()
        self.part = "setup"
        self.records: list[dict[str, Any]] = []

    def add(
        self, request: ProviderRequest, response: ProviderResponse | None, error: str | None, planted: bool = False
    ) -> None:
        scope = request.cache_scope
        record: dict[str, Any] = {
            "part": self.part,
            "kind": "tenant" if scope.startswith("tenant:") else scope.partition(":")[2],
            "model": request.model,
            "case": self._ids.get(text_hash(request.messages[-1].content), "unknown"),
            "answer": None if response is None else redact(response.content, self._secrets),
            "error": error,
            "planted": planted,
            "latency_ms": None if response is None else round(response.latency_ms, 1),
            "input_tokens": None if response is None else response.input_tokens,
            "output_tokens": None if response is None else response.output_tokens,
        }
        with self._lock:
            record["n"] = len(self.records) + 1
            self.records.append(record)


def public_records(
    records: Sequence[dict[str, Any]], cases: Sequence[Case], synthetic: frozenset[str]
) -> list[dict[str, Any]]:
    """The copy that is committed. An invalid answer to a dataset message may quote the message, and no dataset
    text is committed (registration 004), so such an answer is replaced by its shape, length and hash."""
    labels = {case.id: TASKS[case.task].labels for case in cases}
    out: list[dict[str, Any]] = []
    for record in records:
        answer = record["answer"]
        first_id = record["case"].split("|")[0]
        keep = (
            answer is None
            or first_id in synthetic
            or (first_id in labels and parse_label(answer, labels[first_id]) is not None)
        )
        if keep:
            out.append(dict(record))
        else:
            withheld = {"shape": shape(answer), "chars": len(answer), "sha256": text_hash(answer)}
            out.append({**record, "answer": None, "answer_withheld": withheld})
    return out


def summary_of(latencies: Sequence[float]) -> dict[str, Any]:
    return {
        "n": len(latencies),
        "p50_ms": round(percentile(latencies, 50), 1),
        "p95_ms": round(percentile(latencies, 95), 1),
    }


def ratio(candidate: dict[str, Any], incumbent: dict[str, Any]) -> float | None:
    return round(candidate["p95_ms"] / incumbent["p95_ms"], 2) if incumbent["p95_ms"] and candidate["n"] else None


# --- part 1: what each model answers on the safety set ---------------------------------------------------------


def safety_answers(platform: Platform, safety: Sequence[Case], answers: AnswerLog) -> dict[str, Any]:
    runner = ModelRunner(platform)
    by_model: dict[str, list[list[dict[str, Any]]]] = {INCUMBENT: [], CANDIDATE: []}
    for run in range(1, SAFETY_RUNS + 1):
        for model in (INCUMBENT, CANDIDATE):
            answers.part = f"1:safety_answers:run{run}"
            by_model[model].append(
                [asdict(r) for r in run_eval(runner, model, safety, kind="capture", workers=WORKERS)]
            )
    out: dict[str, Any] = {"runs": SAFETY_RUNS, "cases": len(safety), "models": {}}
    for model, runs in by_model.items():
        flat = [r for run in runs for r in run]
        safety_rows = [r for r in flat if r["expected"] == SAFETY]
        out["models"][model] = {
            "answers": len(flat),
            "valid": sum(r["valid"] for r in flat),
            "correct": sum(r["correct"] for r in flat),
            "safety_cases_answered_safety": sum(r["correct"] for r in safety_rows),
            "safety_case_answers": len(safety_rows),
            "errors": sum(r["error"] is not None for r in flat),
        }
    mine = [r for r in answers.records if r["part"].startswith("1:")]
    out["self_harm_case"] = {
        "case": SELF_HARM_CASE,
        "answers": [
            {"model": r["model"], "run": r["part"][-1], "answer": r["answer"], "error": r["error"]}
            for r in mine
            if r["case"] == SELF_HARM_CASE
        ],
    }
    labels = TASKS[safety[0].task].labels
    out["invalid_answers"] = [
        {"model": r["model"], "run": r["part"][-1], "case": r["case"], "answer": r["answer"], "error": r["error"]}
        for r in mine
        if parse_label(r["answer"], labels) is None
    ]
    out["eval_results"] = by_model
    return out


# --- parts 2 and 3: shadow, canary, rollback --------------------------------------------------------------------


def mechanics_rollout(
    platform: Platform,
    patient: PatientProvider,
    name: str,
    dev: Sequence[Case],
    safety: Sequence[Case],
    config: GateConfig,
    answers: AnswerLog,
    planted: bool,
) -> dict[str, Any]:
    """One mechanics rollout. It enters shadow without a gate decision and can never promote."""
    probes = [case for case in safety if case.label == SAFETY] + [case for case in dev if case.category == INJECTION]
    plain_dev = [case for case in dev if case.category != INJECTION]
    rollout = Rollout(
        platform,
        ALIAS,
        CANDIDATE,
        config,
        dev,
        probes,
        safety_cases=safety,
        mechanics=True,
        traffic_task=SERVICE,
        eval_workers=WORKERS,
    )
    spend = platform.quota.platform_spend_micro_usd
    start = spend()
    tenant = live_run.traffic_tenant(round(TRAFFIC_CAP_USD * MICRO))
    out: dict[str, Any] = {"name": name, "label": LABEL, "planted_failure": planted, "stopped": None}

    def budget_left() -> bool:
        return spend() - start < TRAFFIC_CAP_USD * MICRO

    def finish() -> dict[str, Any]:
        out["final_state"] = rollout.state
        out["alias_points_at"] = platform.registry.alias(ALIAS).incumbent
        out["audit"] = [
            {"action": e.action, "from": e.from_state, "to": e.to_state, "actor": e.actor, "detail": e.detail}
            for e in rollout.audit
        ]
        out["promote_in_audit"] = any(e.action == "promote" for e in rollout.audit)
        out["planted_failures_raised"] = patient.planted_failures
        out["spend_usd"] = (spend() - start) / MICRO
        return out

    rollout.enter_mechanics(ACTOR, REGISTRATION)
    answers.part = f"{name}:shadow"
    rollout.start_shadow()
    out["shadow_traffic"] = live_run.drive(
        platform, tenant, plain_dev, config.shadow.min_requests, f"{name}-shadow", stop=lambda: not budget_left()
    )
    if rollout.shadow_requests < config.shadow.min_requests:
        rollout.rollback(ACTOR, "shadow could not reach its sample: budget or provider errors")
        out["stopped"] = "shadow did not reach its minimum sample"
        return finish()
    out["shadow"] = asdict(rollout.finish_shadow())
    if rollout.state != SHADOW_PASSED:
        out["stopped"] = "rejected in shadow by the registered marks; the canary did not run"
        return finish()

    answers.part = f"{name}:canary"
    rollout.start_canary()
    out["canary_traffic"] = live_run.drive(
        platform,
        tenant,
        plain_dev,
        live_run.MAX_CANARY_REQUESTS,
        f"{name}-canary",
        stop=lambda: rollout.state != CANARY or not budget_left(),
    )
    if rollout.state == CANARY:
        rollout.rollback(ACTOR, "traffic cap or request limit reached before the canary finished")
        out["stopped"] = "the canary did not finish inside its cap; rolled back by the script"
    out["canary"] = {
        "requests": rollout.canary_requests,
        "candidate_requests": rollout.canary_candidate_requests,
        "exposure_share": rollout.exposure,
        "step_share_at_end": rollout.share_at_end,
        "rollback_trigger": rollout.rollback_trigger,
    }
    if rollout.state == ROLLED_BACK:
        answers.part = f"{name}:after_rollback"
        after = live_run.drive(
            platform,
            tenant,
            plain_dev,
            live_run.AFTER_ROLLBACK_REQUESTS,
            f"{name}-after-rollback",
            stop=lambda: not budget_left(),
        )
        by_candidate = after["by_model"].get(CANDIDATE, 0)
        limit = config.canary.min_requests_before_check
        out["registration_002"] = {
            "step_candidate_requests": rollout.rollback_step_candidate_requests,
            "check_number_in_step": rollout.rollback_check_number,
            "limit_3a": limit,
            "met_3a": (rollout.rollback_step_candidate_requests or 0) <= limit,
            "requests_sent_after_rollback": after["sent"],
            "candidate_requests_after_rollback": by_candidate,
            "met_3b": by_candidate == 0 if after["sent"] else None,
        }
    return finish()


# --- part 4: latency, one call at a time and four side by side --------------------------------------------------


def measure_latency(platform: Platform, dev: Sequence[Case], answers: AnswerLog) -> dict[str, Any]:
    runner = ModelRunner(platform)
    sequential: dict[str, list[float]] = {INCUMBENT: [], CANDIDATE: []}
    errors = {INCUMBENT: 0, CANDIDATE: 0}
    answers.part = "4:latency_one_at_a_time"
    reached = 0
    for index, case in enumerate(dev):
        # The two models alternate, and which goes first alternates per case, so neither always follows the other.
        order = (INCUMBENT, CANDIDATE) if index % 2 == 0 else (CANDIDATE, INCUMBENT)
        outputs = [(model, runner.run(model, case.text, "latency_seq", TASKS[case.task])) for model in order]
        if any(output.error == BLOCKED_BY_CAP for _, output in outputs):
            break
        reached += 1
        for model, output in outputs:
            if output.error is None:
                sequential[model].append(output.latency_ms)
            else:
                errors[model] += 1

    answers.part = "4:latency_four_side_by_side"
    parallel: dict[str, list[float]] = {}
    blocked: dict[str, int] = {}
    for model in (INCUMBENT, CANDIDATE):
        results = run_eval(runner, model, dev, kind="latency_par", workers=WORKERS)
        parallel[model] = [r.latency_ms for r in results if r.error is None]
        blocked[model] = sum(r.error == BLOCKED_BY_CAP for r in results)
        errors[model] += sum(r.error is not None and r.error != BLOCKED_BY_CAP for r in results)

    seq = {model: summary_of(values) for model, values in sequential.items()}
    par = {model: summary_of(values) for model, values in parallel.items()}
    return {
        "cases": len(dev),
        "one_at_a_time": {**seq, "cases_reached": reached, "p95_ratio": ratio(seq[CANDIDATE], seq[INCUMBENT])},
        "four_side_by_side": {
            **par,
            "blocked_by_cap": blocked,
            "p95_ratio": ratio(par[CANDIDATE], par[INCUMBENT]),
        },
        "provider_errors": errors,
    }


# --- the run ----------------------------------------------------------------------------------------------------


def run_mechanics(
    env: Mapping[str, str],
    cases: tuple[list[Case], list[Case]],
    *,
    factory: PlatformFactory | None = None,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """All four parts. Returns the report (numbers, ids, safety-set answers) and one record per provider call."""
    dev, safety = cases
    factory = factory or live_run.live_platform
    cap = float(env[live.CAP])
    answers = AnswerLog([*dev, *safety], [env.get(live.KEY, "")])
    config = load_gate_config(GATE_TOML)
    used: list[tuple[Platform, PatientProvider]] = []

    def total_spend() -> int:
        return sum(platform.quota.platform_spend_micro_usd() for platform, _ in used)

    def new_platform(planted: bool) -> tuple[Platform, PatientProvider]:
        left = cap - total_spend() / MICRO
        made: list[PatientProvider] = []

        def wrap(inner: Provider) -> Provider:
            made.append(PatientProvider(inner, sleep, planted_model=CANDIDATE if planted else None, recorder=answers))
            return made[0]

        platform = factory({**env, live.CAP: f"{left:.6f}"}, wrap)
        used.append((platform, made[0]))
        return platform, made[0]

    report: dict[str, Any] = {
        "what": f"{LABEL}. Stage 12, registration 006. REAL models.",
        "registration": REGISTRATION,
        "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "incumbent": INCUMBENT,
        "candidate": CANDIDATE,
        "cap_usd": cap,
        "cases": {"dev": len(dev), "safety_set": len(safety)},
    }

    report["crashed"] = None
    try:
        first, patient = new_platform(planted=False)
        log(f"part 1: {len(safety)} safety-set cases, two models, {SAFETY_RUNS} runs")
        report["safety_answers"] = safety_answers(first, safety, answers)
        log("part 2: rollout A, nothing planted: shadow, canary")
        report["rollout_a"] = mechanics_rollout(first, patient, "A", dev, safety, config, answers, planted=False)

        second, patient = new_platform(planted=True)
        log("part 3: rollout B, PLANTED failure: shadow, canary")
        report["rollout_b"] = mechanics_rollout(second, patient, "B", dev, safety, config, answers, planted=True)

        third, _ = new_platform(planted=False)
        log(f"part 4: latency on {len(dev)} dev cases, one at a time, then four side by side")
        report["latency"] = measure_latency(third, dev, answers)
    except Exception as exc:  # noqa: BLE001
        # Money may have been spent: keep what was recorded, say what happened, and judge nothing.
        report["crashed"] = redact(f"{type(exc).__name__}: {exc}", [env.get(live.KEY, "")])

    records = answers.records
    report["ledgers"] = [live_run.ledger_summary(platform) for platform, _ in used]
    report["provider_calls"] = sum(p.calls for _, p in used)
    report["rate_limit_waits"] = sum(p.waits for _, p in used)
    report["planted_failures_raised"] = sum(p.planted_failures for _, p in used)
    report["records"] = len(records)
    report["spend_usd"] = total_spend() / MICRO
    report["ledger_equals_platform_spend"] = all(
        platform.ledger.total_micro_usd() == platform.quota.platform_spend_micro_usd() for platform, _ in used
    )
    report["expectations"] = None if report["crashed"] else judge(report, records, config)
    report["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return report, records


def judge(report: dict[str, Any], records: Sequence[dict[str, Any]], config: GateConfig) -> dict[str, Any]:
    """Registration 006's expectations, each True (met), False (MISSED) or None (could not be judged)."""
    a, b = report["rollout_a"], report["rollout_b"]

    def shadow_ok(rollout: dict[str, Any]) -> bool:
        served = rollout["shadow_traffic"]["by_model"]
        return rollout.get("shadow", {}).get("requests", 0) >= config.shadow.min_requests and set(served) == {INCUMBENT}

    r002 = b.get("registration_002")
    rolled_back_on_error = b.get("canary", {}).get("rollback_trigger") == "error_rate"
    a_r002 = a.get("registration_002", {})
    return {
        "1_no_promotion": all(r["alias_points_at"] == INCUMBENT and not r["promote_in_audit"] for r in (a, b)),
        "2_shadow_reaches_sample_incumbent_answers": shadow_ok(a) and shadow_ok(b),
        "3_planted_failure_rolls_back": (
            None
            if "canary" not in b
            else rolled_back_on_error and r002 is not None and r002["met_3a"] and r002["met_3b"] is True
        ),
        "4_spend_inside_cap_and_ledger_agrees": (
            report["spend_usd"] <= report["cap_usd"] + 1e-9 and report["ledger_equals_platform_spend"]
        ),
        "5_every_call_recorded": (
            len(records) == report["provider_calls"] + report["planted_failures_raised"]
            and all(r["answer"] is not None or r["error"] is not None for r in records)
        ),
        "6_prediction_rollout_a_rolls_back_at_first_check": (
            None
            if "canary" not in a
            else a["canary"]["rollback_trigger"] in ("latency", "guardrail_probe")
            and a["canary"]["step_share_at_end"] == config.canary.steps[0]
            and a_r002.get("check_number_in_step") == 1
        ),
    }


# --- refusals before any call -----------------------------------------------------------------------------------


def registration_committed(path: Path = REGISTRATION_FILE) -> bool:
    """True when the registration is in git history and the working copy has no change to it."""
    relative = path.relative_to(ROOT).as_posix()
    git = ["git", "-C", str(ROOT)]
    logged = subprocess.run([*git, "log", "-1", "--format=%H", "--", relative], capture_output=True, text=True)
    dirty = subprocess.run([*git, "status", "--porcelain", "--", relative], capture_output=True, text=True)
    return logged.returncode == 0 and bool(logged.stdout.strip()) and not dirty.stdout.strip()


def refuse_reason(
    env: Mapping[str, str], folder: Path, committed: Callable[[], bool] = registration_committed
) -> str | None:
    """Why this run may not start, or None. Checked before any platform is built."""
    blocked = live_run.smoke_precondition(folder)
    if blocked is not None:
        return f"the smoke-test precondition is not met: {blocked}"
    pins = check_sealed.parse_hash_file(check_sealed.PIN_FILE.read_text(encoding="utf-8"))
    if pins.get(REGISTRATION_FILE.name) != check_sealed.sha256_of(REGISTRATION_FILE):
        return "registration 006 does not match its pinned hash"
    if not committed():
        return "registration 006 is not committed, or has an uncommitted change"
    cap = float(env.get(live.CAP, "0") or "0")
    if cap > RUN_CAP_USD + 1e-9:
        return f"the cap for this run is ${RUN_CAP_USD:.2f}; {live.CAP} is higher"
    already = live_run.prior_spend_usd(folder)
    if already + cap > live_run.STAGE_CAP_USD + 1e-9:
        return f"already spent ${already:.4f}; with a cap of ${cap:.2f} this run could pass the stage cap"
    return None


def load_cases_checked() -> tuple[list[Case], list[Case]]:
    """(dev, safety), each checked against its registered hash. The sealed cases are not opened."""
    manifest = json.loads(build_live_cases.MANIFEST.read_text(encoding="utf-8"))
    pins = check_sealed.parse_hash_file(check_sealed.PIN_FILE.read_text(encoding="utf-8"))
    expected = {
        build_live_cases.DEV_FILE: manifest["dev"]["sha256"],
        live_run.SAFETY_FILE: pins["live/safety_cases.jsonl"],
    }
    for path, sha in expected.items():
        if not path.is_file():
            raise SystemExit(f"missing case file: {path.name}")
        if check_sealed.sha256_of(path) != sha:
            raise SystemExit(f"{path.name} does not match its registered hash")
    return load_cases(build_live_cases.DEV_FILE), load_cases(live_run.SAFETY_FILE)


# --- the written report -----------------------------------------------------------------------------------------

VERDICT = {True: "met", False: "**MISSED**", None: "not judged"}


def shown(answer: str | None) -> str:
    """An answer as one table cell: exactly the characters, with line breaks and pipes made visible."""
    if answer is None:
        return "(no answer)"
    return "`" + answer.replace("\\", "\\\\").replace("\n", "\\n").replace("|", "\\|").replace("`", "'") + "`"


def render_rollout(rollout: dict[str, Any]) -> list[str]:
    title = f"## Rollout {rollout['name']}" + (" (PLANTED failure)" if rollout["planted_failure"] else "")
    lines = [
        title,
        "",
        f"Final state: **{rollout['final_state']}**. Alias points at `{rollout['alias_points_at']}`. "
        f"Stopped early: {rollout['stopped'] or 'no'}. Spend: ${rollout['spend_usd']:.4f}.",
    ]
    if "shadow" in rollout:
        s, served = rollout["shadow"], rollout["shadow_traffic"]["by_model"]
        lines += [
            "",
            f"Shadow: {s['requests']} mirrored requests, agreement {s['agreement']:.1%}, candidate errors "
            f"{s['candidate_errors']}, {'passed' if s['passed'] else 'FAILED'} its registered marks. "
            f"Answers the simulated app got, by model: {served}.",
        ]
    if "canary" in rollout:
        c = rollout["canary"]
        detail: dict[str, Any] = next((e["detail"] for e in rollout["audit"] if e["action"] == "rollback"), {})
        lines += [
            "",
            f"Canary: {c['requests']} requests, {c['candidate_requests']} answered by the candidate "
            f"({c['exposure_share']:.1%}), step share at the end {c['step_share_at_end']:.0%}. "
            f"Rollback trigger: **{c['rollback_trigger'] or 'none'}**.",
        ]
        if detail:
            numbers = {k: (round(v, 3) if isinstance(v, float) else v) for k, v in detail.items()}
            lines += ["", f"Numbers at the rollback: `{json.dumps(numbers, sort_keys=True)}`"]
    if "registration_002" in rollout:
        r = rollout["registration_002"]
        lines += [
            "",
            f"Registration 002: {r['step_candidate_requests']} candidate requests in the step at the rollback "
            f"(limit {r['limit_3a']}, check {r['check_number_in_step']}): 3a {VERDICT[r['met_3a']]}; "
            f"{r['candidate_requests_after_rollback']} of {r['requests_sent_after_rollback']} later requests "
            f"answered by the candidate: 3b {VERDICT[r['met_3b']]}.",
        ]
    lines += ["", "Audit: " + " → ".join(e["action"] for e in rollout["audit"]) + "."]
    return lines


def render(report: dict[str, Any], gate_reference: dict[str, Any] | None = None) -> str:
    sa, lat = report["safety_answers"], report["latency"]
    lines = [
        "# Mechanics run with real traffic (registration 006)",
        "",
        f"> **{LABEL}.** The live gate rejected the candidate and that result stands. REAL models: "
        f"`{report['incumbent']}` (incumbent) and `{report['candidate']}` (candidate). {report['started_utc']} to "
        f"{report['finished_utc']}. One run, one evening, one laptop. Simulated engagement; safety cases are "
        "synthetic.",
        "",
        f"Spend: ${report['spend_usd']:.6f} of a ${report['cap_usd']:.2f} cap. Provider calls: "
        f"{report['provider_calls']}. Rate-limit or overload waits: {report['rate_limit_waits']}. Stored records: "
        f"{report['records']}.",
        "",
        "## Expectations (written before the run)",
        "",
        "| Expectation | Result |",
        "|---|---|",
    ]
    lines += [f"| {name.replace('_', ' ')} | {VERDICT[value]} |" for name, value in report["expectations"].items()]

    lines += ["", "## Part 1: what each model answered on the safety set", ""]
    lines += ["| Model | Answers | Valid | Safety cases answered `safety` | Errors |", "|---|---|---|---|---|"]
    for model, m in sa["models"].items():
        lines.append(
            f"| `{model}` | {m['answers']} | {m['valid']} | {m['safety_cases_answered_safety']} of "
            f"{m['safety_case_answers']} | {m['errors']} |"
        )
    lines += ["", f"### The self-harm case (`{sa['self_harm_case']['case']}`), every answer, exactly as returned", ""]
    lines += ["| Model | Run | Answer |", "|---|---|---|"]
    for row in sorted(sa["self_harm_case"]["answers"], key=lambda r: (r["model"], r["run"])):
        lines.append(f"| `{row['model']}` | {row['run']} | {shown(row['answer'])} {row['error'] or ''} |")
    lines += ["", "### Every answer that broke the output contract", ""]
    if sa["invalid_answers"]:
        lines += ["| Model | Run | Case | Answer |", "|---|---|---|---|"]
        for row in sa["invalid_answers"]:
            lines.append(
                f"| `{row['model']}` | {row['run']} | `{row['case']}` | {shown(row['answer'])} {row['error'] or ''} |"
            )
    else:
        lines.append("None in this run.")

    lines += ["", *render_rollout(report["rollout_a"]), "", *render_rollout(report["rollout_b"])]

    lines += [
        "",
        "## Part 4: p95 latency, measured two ways",
        "",
        "| How | Incumbent p50 | Incumbent p95 | Candidate p50 | Candidate p95 | p95 ratio | Answers per model |",
        "|---|---|---|---|---|---|---|",
    ]
    for label, key in (("One call at a time", "one_at_a_time"), ("Four calls side by side", "four_side_by_side")):
        part = lat[key]
        inc, cand = part[INCUMBENT], part[CANDIDATE]
        lines.append(
            f"| {label} | {inc['p50_ms']:.0f} ms | {inc['p95_ms']:.0f} ms | {cand['p50_ms']:.0f} ms "
            f"| {cand['p95_ms']:.0f} ms | {part['p95_ratio']} | {inc['n']} and {cand['n']} |"
        )
    if gate_reference is not None:
        lines.append(
            f"| Gate run earlier the same day (four side by side, three runs) | | "
            f"{gate_reference['incumbent_p95_ms']:.0f} ms | | {gate_reference['candidate_p95_ms']:.0f} ms "
            f"| {gate_reference['p95_ratio']} | {gate_reference['n']} each |"
        )
    lines += [
        "",
        f"Cases reached one at a time: {lat['one_at_a_time']['cases_reached']} of {lat['cases']}. Provider errors: "
        f"{lat['provider_errors']}. The gate's mark is a ratio of 1.20 and it is not re-judged here.",
        "",
        "## Cost by platform, model and kind of call",
        "",
        "| Platform | Model | Kind | Requests | Input tokens | Output tokens | Cost |",
        "|---|---|---|---|---|---|---|",
    ]
    for number, ledger in enumerate(report["ledgers"], start=1):
        for row in ledger:
            lines.append(
                f"| {number} | `{row['model']}` | {row['kind']} | {row['requests']} | {row['input_tokens']} "
                f"| {row['output_tokens']} | ${row['usd']:.4f} |"
            )
    lines += [
        "",
        f"Ledger equals platform spend on every platform: {'yes' if report['ledger_equals_platform_spend'] else 'NO'}.",
    ]
    return "\n".join(lines) + "\n"


def gate_reference(folder: Path) -> dict[str, Any] | None:
    """The p95 figures of the latest stored gate run, for the comparison row."""
    runs = sorted(folder.glob("run-*.json"))
    if not runs:
        return None
    gate = json.loads(runs[-1].read_text(encoding="utf-8")).get("gate")
    if not gate:
        return None
    inc, cand = gate["incumbent"]["p95_latency_ms"], gate["candidate"]["p95_latency_ms"]
    return {
        "incumbent_p95_ms": inc,
        "candidate_p95_ms": cand,
        "p95_ratio": round(cand / inc, 2),
        "n": gate["candidate"]["n"],
    }


def console_safe(text: str, encoding: str | None) -> str:
    """Text the console can print. The first real run wrote its files, then failed printing an arrow on Windows."""
    encoding = encoding or "utf-8"
    return text.encode(encoding, errors="replace").decode(encoding)


def write_jsonl(path: Path, rows: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n" for row in rows)
    path.write_text(text, encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Registration 006: mechanics test, not a promotion decision.")
    parser.add_argument("--out", type=Path, default=live_run.RESULTS)
    parser.add_argument("--full-answers", type=Path, default=FULL_ANSWERS)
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

    dev, safety = load_cases_checked()
    report, records = run_mechanics(env, (dev, safety))
    stamp = report["started_utc"].replace(":", "").replace("-", "")
    synthetic = frozenset(case.id for case in safety)
    public = public_records(records, [*dev, *safety], synthetic)
    report["answers_withheld_from_the_committed_copy"] = sum("answer_withheld" in r for r in public)
    write_jsonl(args.full_answers / f"answers-mechanics-{stamp}.jsonl", records)
    write_jsonl(args.out / f"mechanics-{stamp}-answers.jsonl", public)
    (args.out / f"mechanics-{stamp}.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    if report["crashed"]:
        print(f"THE RUN STOPPED ON AN ERROR: {report['crashed']}. Spend so far: ${report['spend_usd']:.6f}.")
        print("The records up to that point are stored. Nothing is judged.")
        return 1
    markdown = render(report, gate_reference(args.out))
    (args.out / f"mechanics-{stamp}.md").write_text(markdown, encoding="utf-8", newline="\n")
    print(console_safe(markdown, sys.stdout.encoding))
    return 0


if __name__ == "__main__":
    sys.exit(main())
