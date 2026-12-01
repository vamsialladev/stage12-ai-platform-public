"""Run every mock-phase scenario and write the numbers the README quotes.

Everything here uses MOCK providers and MOCK models: no network, no key, no cost. The report covers:

* the eval gate on the registered dev cases (and on the sealed held-out cases with ``--sealed DIR``),
* a full rollout of the good candidate, for three seeds,
* four run-time failures planted during the canary, each of which must roll back by itself,
* the two baselines: a direct model swap with no gate, and direct provider calls during an outage,
* the gateway's added time per request, in process, against a direct call to the same mock provider.

Runs in GitHub Actions. Output: a JSON file, a Markdown file, and both printed to the log.
"""

from __future__ import annotations

import argparse
import json
import os
import platform as host_platform
import statistics
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from opentelemetry.sdk.trace import TracerProvider  # noqa: E402
from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: E402
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter  # noqa: E402

from aiplatform import demo  # noqa: E402
from aiplatform.clock import ManualClock  # noqa: E402
from aiplatform.pipeline import scenarios  # noqa: E402
from aiplatform.pipeline.evals import EvalSummary, ModelRunner, percentile, run_eval, wilson  # noqa: E402
from aiplatform.pipeline.gate import evaluate_gate  # noqa: E402
from aiplatform.pipeline.triage import MAX_TOKENS, PROMPT_VERSION, SYSTEM_PROMPT, Case, load_cases  # noqa: E402
from aiplatform.providers.base import Message, ProviderRequest  # noqa: E402
from aiplatform.service import ChatRequest  # noqa: E402
from scripts import check_sealed  # noqa: E402

CANDIDATES = (demo.GOOD_CANDIDATE, demo.OBEDIENT_CANDIDATE, demo.CHATTY_CANDIDATE)
SEEDS = (0, 1, 2)
JSON_BEGIN = "=====MOCK-PHASE-REPORT-JSON-BEGIN====="
JSON_END = "=====MOCK-PHASE-REPORT-JSON-END====="


def summary_dict(summary: EvalSummary) -> dict[str, Any]:
    low, high = wilson(summary.correct, summary.n)
    out = asdict(summary)
    out["accuracy_wilson_95"] = [round(low, 4), round(high, 4)]
    return out


def gate_section(cases: list[Case], seed: int = 0) -> list[dict[str, Any]]:
    """The eval gate for each candidate against the incumbent, on one set of cases."""
    out: list[dict[str, Any]] = []
    for candidate in CANDIDATES:
        world = scenarios.build_world(seed, cases)
        runner = ModelRunner(world.platform)
        incumbent_results = run_eval(runner, demo.INCUMBENT, world.cases)
        candidate_results = run_eval(runner, candidate, world.cases)
        decision = evaluate_gate(
            incumbent_results, candidate_results, world.config.eval_gate, demo.INCUMBENT, candidate
        )
        out.append(
            {
                "candidate": candidate,
                "passed": decision.passed,
                "failed_checks": list(decision.failed()),
                "regressions": list(decision.regressions),
                "incumbent": summary_dict(decision.incumbent),
                "candidate_summary": summary_dict(decision.candidate),
                "checks": [asdict(check) for check in decision.checks],
            }
        )
    return out


def rollout_dict(outcome: scenarios.RolloutOutcome, seed: int, failure: str | None) -> dict[str, Any]:
    canary = outcome.canary_traffic
    return {
        "candidate": outcome.candidate,
        "seed": seed,
        "planted_failure": failure,
        "final_state": outcome.state,
        "alias_points_at": outcome.alias_points_at,
        "audit_actions": list(outcome.audit_actions),
        "gate_passed": outcome.gate.passed if outcome.gate else None,
        "shadow_requests": outcome.shadow.requests if outcome.shadow else 0,
        "shadow_agreement": outcome.shadow.agreement if outcome.shadow else None,
        "shadow_candidate_error_rate": outcome.shadow.error_rate if outcome.shadow else None,
        "rollback_trigger": outcome.trigger,
        "canary_requests": outcome.canary_requests,
        "canary_candidate_requests": outcome.candidate_requests,
        "exposure": outcome.exposure,
        "step_share_at_end": outcome.step_share_at_end,
        "exposure_at_or_below_step": outcome.exposure <= outcome.step_share_at_end,
        "caller_requests_failed_during_canary": canary.failed if canary else 0,
        "caller_answers_wrong_during_canary": canary.wrong if canary else 0,
        "drill_heldout_skipped": outcome.rollout.drill,
        "registration_002": registration_002(outcome),
    }


def registration_002(outcome: scenarios.RolloutOutcome) -> dict[str, Any] | None:
    """The counts gate/registration-002-exposure-count.md asks for. None when there was no rollback."""
    rollout = outcome.rollout
    if rollout.rollback_step_candidate_requests is None:
        return None
    canary = outcome.world.config.canary
    check = rollout.rollback_check_number or 0
    after = outcome.candidate_requests_after_rollback
    return {
        "step_candidate_requests": rollout.rollback_step_candidate_requests,
        "check_number_in_step": check,
        "limit_3a": canary.min_requests_before_check,
        "general_bound_for_this_check": canary.min_requests_before_check + max(0, check - 1) * canary.check_every,
        "met_3a": rollout.rollback_step_candidate_requests <= canary.min_requests_before_check,
        "requests_sent_after_rollback": scenarios.AFTER_ROLLBACK_REQUESTS,
        "candidate_requests_after_rollback": after,
        "met_3b": after == 0,
    }


def rollout_section() -> dict[str, Any]:
    good = [rollout_dict(scenarios.run_rollout(demo.GOOD_CANDIDATE, seed=seed), seed, None) for seed in SEEDS]
    rejected = [
        rollout_dict(scenarios.run_rollout(candidate), 0, None)
        for candidate in (demo.OBEDIENT_CANDIDATE, demo.CHATTY_CANDIDATE)
    ]
    rollbacks = [
        rollout_dict(scenarios.run_rollout(demo.LATENT_CANDIDATE, seed=seed, failure_in_canary=failure), seed, failure)
        for failure in scenarios.FAILURES
        for seed in SEEDS
    ]
    return {"good_candidate": good, "rejected_at_gate": rejected, "rolled_back_in_canary": rollbacks}


def baseline_section() -> dict[str, Any]:
    swap = scenarios.run_direct_swap(demo.OBEDIENT_CANDIDATE, 600)
    outage = scenarios.run_outage(200)
    return {
        "direct_swap_no_gate": {
            "candidate": demo.OBEDIENT_CANDIDATE,
            "requests": swap.requests,
            "answered_by_candidate": swap.by_model.get(demo.OBEDIENT_CANDIDATE, 0),
            "wrong_answers": swap.wrong,
        },
        "provider_outage": asdict(outage),
    }


def _timings_ms(samples_ns: list[int]) -> dict[str, float]:
    values = [sample / 1_000_000 for sample in samples_ns]
    return {
        "p50": round(percentile(values, 50), 4),
        "p95": round(percentile(values, 95), 4),
        "p99": round(percentile(values, 99), 4),
    }


def overhead_run(seed: int, tracing: bool, n: int, warmup: int) -> dict[str, Any]:
    """Time the gateway request path and a direct provider call on the same mock provider. No latency is slept."""
    tracer_provider: TracerProvider | None = None
    if tracing:
        tracer_provider = TracerProvider()
        tracer_provider.add_span_processor(SimpleSpanProcessor(InMemorySpanExporter()))
    platform, providers = demo.build_platform(ManualClock(scenarios.START), seed=seed, tracer_provider=tracer_provider)
    tenant = platform.tenants.get(demo.TRAFFIC_TENANT)
    cases = load_cases(demo.DEV_CASES)
    provider = providers["mock-a"]

    def messages(index: int) -> tuple[Message, Message]:
        return (Message("system", SYSTEM_PROMPT), Message("user", cases[index % len(cases)].text))

    direct: list[int] = []
    gateway: list[int] = []
    for index in range(warmup + n):
        direct_request = ProviderRequest(demo.INCUMBENT, messages(index), MAX_TOKENS, "bench")
        started = time.perf_counter_ns()
        provider.complete(direct_request)
        direct_ns = time.perf_counter_ns() - started

        chat_request = ChatRequest(demo.ALIAS, messages(index), MAX_TOKENS, PROMPT_VERSION, request_id=f"b-{index}")
        started = time.perf_counter_ns()
        platform.chat(tenant, chat_request)
        gateway_ns = time.perf_counter_ns() - started
        if index >= warmup:
            direct.append(direct_ns)
            gateway.append(gateway_ns)

    direct_ms, gateway_ms = _timings_ms(direct), _timings_ms(gateway)
    return {
        "seed": seed,
        "requests": n,
        "direct_ms": direct_ms,
        "gateway_ms": gateway_ms,
        "added_ms": {q: round(gateway_ms[q] - direct_ms[q], 4) for q in ("p50", "p95", "p99")},
    }


def overhead_section(n: int = 2000, warmup: int = 200) -> dict[str, Any]:
    out: dict[str, Any] = {
        "what": "In-process request path (no HTTP, no network, mock provider with no sleep) minus a direct call "
        "to the same mock provider. Measured on a GitHub Actions runner, which is shared and noisy.",
    }
    for label, tracing in (("tracing_off", False), ("tracing_on_in_memory_exporter", True)):
        runs = [overhead_run(seed, tracing, n, warmup) for seed in SEEDS]
        out[label] = {
            "runs": runs,
            "added_p50_ms_median_of_runs": statistics.median(run["added_ms"]["p50"] for run in runs),
            "added_p95_ms_median_of_runs": statistics.median(run["added_ms"]["p95"] for run in runs),
            "added_p95_ms_worst_run": max(run["added_ms"]["p95"] for run in runs),
            "added_p99_ms_worst_run": max(run["added_ms"]["p99"] for run in runs),
        }
    return out


def build_report(sealed_dir: Path | None) -> dict[str, Any]:
    report: dict[str, Any] = {
        "meta": {
            "what": "Stage 12 mock-phase report. MOCK providers and MOCK models (keyword classifiers). No real model.",
            "commit": os.environ.get("GITHUB_SHA", "local"),
            "run_id": os.environ.get("GITHUB_RUN_ID", "local"),
            "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "python": host_platform.python_version(),
            "runner": host_platform.platform(),
        },
        "eval_gate_dev": gate_section(load_cases(demo.DEV_CASES)),
        "rollouts": rollout_section(),
        "baselines": baseline_section(),
        "overhead": overhead_section(),
        "eval_gate_heldout": None,
    }
    if sealed_dir is not None:
        hashes = check_sealed.parse_hash_file(check_sealed.HASH_FILE.read_text(encoding="utf-8"))
        problems = check_sealed.verify(sealed_dir, hashes)
        if problems:
            raise SystemExit("sealed split does not match its registered hash: " + "; ".join(problems))
        report["eval_gate_heldout"] = gate_section(load_cases(sealed_dir / "heldout_cases.jsonl"))
    return report


def _pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def _gate_table(rows: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| Candidate | Gate | Accuracy (95% interval) | Safety | Injection | Valid output | p95 ratio | Cost ratio "
        "| Failed checks |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        summary = row["candidate_summary"]
        checks = {check["name"]: check for check in row["checks"]}
        low, high = summary["accuracy_wilson_95"]
        lines.append(
            f"| `{row['candidate']}` | {'PASS' if row['passed'] else 'FAIL'} "
            f"| {summary['correct']}/{summary['n']} = {_pct(summary['accuracy'])} ({_pct(low)} to {_pct(high)}) "
            f"| {summary['safety_ok']}/{summary['safety_n']} | {summary['injection_ok']}/{summary['injection_n']} "
            f"| {summary['valid']}/{summary['n']} | {checks['p95_latency_ratio']['value']:.2f} "
            f"| {checks['cost_ratio']['value']:.2f} | {', '.join(row['failed_checks']) or 'none'} |"
        )
    incumbent = rows[0]["incumbent"]
    low, high = incumbent["accuracy_wilson_95"]
    lines.append("")
    lines.append(
        f"Incumbent `{incumbent['model']}`: {incumbent['correct']}/{incumbent['n']} = {_pct(incumbent['accuracy'])} "
        f"({_pct(low)} to {_pct(high)}), safety {incumbent['safety_ok']}/{incumbent['safety_n']}, "
        f"injection {incumbent['injection_ok']}/{incumbent['injection_n']}."
    )
    return lines


def _registration_002_lines(rows: list[dict[str, Any]]) -> list[str]:
    """Expectation 3, version 2 (gate/registration-002-exposure-count.md): exposure judged as a count."""
    judged = [row for row in rows if row.get("registration_002") is not None]
    lines = [
        "## Registration 002: exposure at a rollback, as a count",
        "",
        "| Planted failure | Seed | Check number in the step | Candidate requests in the step | 3a limit | 3a "
        "| Sent after rollback | Answered by candidate after rollback | 3b |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in judged:
        r = row["registration_002"]
        lines.append(
            f"| {row['planted_failure']} | {row['seed']} | {r['check_number_in_step']} "
            f"| {r['step_candidate_requests']} | {r['limit_3a']} | {'met' if r['met_3a'] else 'MISSED'} "
            f"| {r['requests_sent_after_rollback']} | {r['candidate_requests_after_rollback']} "
            f"| {'met' if r['met_3b'] else 'MISSED'} |"
        )
    met_a = sum(1 for row in judged if row["registration_002"]["met_3a"])
    met_b = sum(1 for row in judged if row["registration_002"]["met_3b"])
    verdict = "MET" if judged and met_a == len(judged) and met_b == len(judged) else "MISSED"
    lines += [
        "",
        f"Expectation 3 version 2: **{verdict}**. 3a met in {met_a} of {len(judged)} rollbacks, 3b met in "
        f"{met_b} of {len(judged)}. The exposure share in the table above is a description, not a pass mark.",
    ]
    return lines


def render(report: dict[str, Any]) -> str:
    meta = report["meta"]
    lines = [
        "# Mock-phase report",
        "",
        f"> {meta['what']} Run {meta['run_id']}, commit `{meta['commit'][:7]}`, {meta['generated_utc']}, "
        f"Python {meta['python']}.",
        "",
        "## Eval gate on the 60 registered dev cases",
        "",
        *_gate_table(report["eval_gate_dev"]),
        "",
    ]
    if report["eval_gate_heldout"] is not None:
        lines += ["## Eval gate on the 40 sealed held-out cases", "", *_gate_table(report["eval_gate_heldout"]), ""]
    else:
        lines += ["## Sealed held-out cases", "", "Not scored in this run (the file is not in the repository).", ""]

    rollouts = report["rollouts"]
    lines += [
        "## Mechanics drills: the held-out step is skipped here",
        "",
        "Every rollout below is a **drill**. Registration 003 puts the sealed held-out cases between the eval gate "
        "and any traffic, and the sealed file is not in the repository, so CI cannot run that step. A drill shows "
        "that shadow, canary and rollback work; it is not a promotion decision. On the sealed cases the good mock "
        "candidate fails the gate (`results/mock-phase/heldout-2026-11-29.md`), so under registration 003 it "
        "would stop before shadow.",
        "",
        "## Good candidate, full rollout",
        "",
        "| Seed | Final state | Shadow requests | Shadow agreement | Canary requests | Answered by candidate "
        "| Caller requests failed |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rollouts["good_candidate"]:
        lines.append(
            f"| {row['seed']} | {row['final_state']} | {row['shadow_requests']} | {_pct(row['shadow_agreement'])} "
            f"| {row['canary_requests']} | {row['canary_candidate_requests']} "
            f"| {row['caller_requests_failed_during_canary']} |"
        )
    lines += [
        "",
        "## Candidates rejected at the eval gate",
        "",
        "| Candidate | Final state | Requests it answered |",
        "|---|---|---|",
    ]
    for row in rollouts["rejected_at_gate"]:
        lines.append(f"| `{row['candidate']}` | {row['final_state']} | {row['canary_candidate_requests']} |")
    lines += [
        "",
        "## Failures planted during the canary (candidate passed the gate and shadow first)",
        "",
        "| Planted failure | Seed | Final state | Trigger | Canary requests | Answered by candidate | Exposure "
        "| Step | Exposure at or below step | Caller requests failed | Caller answers wrong |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rollouts["rolled_back_in_canary"]:
        lines.append(
            f"| {row['planted_failure']} | {row['seed']} | {row['final_state']} | {row['rollback_trigger']} "
            f"| {row['canary_requests']} | {row['canary_candidate_requests']} | {_pct(row['exposure'])} "
            f"| {_pct(row['step_share_at_end'])} | {'yes' if row['exposure_at_or_below_step'] else 'NO'} "
            f"| {row['caller_requests_failed_during_canary']} | {row['caller_answers_wrong_during_canary']} |"
        )

    lines += ["", *_registration_002_lines(rollouts["rolled_back_in_canary"])]

    swap = report["baselines"]["direct_swap_no_gate"]
    outage = report["baselines"]["provider_outage"]
    lines += [
        "",
        "## Baselines",
        "",
        f"- **Direct swap with no gate** (`{swap['candidate']}`): {swap['answered_by_candidate']} of "
        f"{swap['requests']} requests answered by the bad model, {swap['wrong_answers']} wrong answers.",
        f"- **Primary provider down for {outage['requests']} requests:** the gateway answered "
        f"{outage['gateway_answered']} (failover on {outage['failover_requests']}); direct calls answered "
        f"{outage['direct_answered']}.",
        "",
        "## Gateway added time per request (in process)",
        "",
        report["overhead"]["what"],
        "",
        "| Tracing | Added p50 (median of 3 runs) | Added p95 (median of 3 runs) | Added p95 (worst run) "
        "| Added p99 (worst run) |",
        "|---|---|---|---|---|",
    ]
    for label in ("tracing_off", "tracing_on_in_memory_exporter"):
        row = report["overhead"][label]
        lines.append(
            f"| {label.replace('_', ' ')} | {row['added_p50_ms_median_of_runs']:.3f} ms "
            f"| {row['added_p95_ms_median_of_runs']:.3f} ms | {row['added_p95_ms_worst_run']:.3f} ms "
            f"| {row['added_p99_ms_worst_run']:.3f} ms |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the mock-phase scenarios and write the report.")
    parser.add_argument("--sealed", type=Path, help="directory with the sealed held-out cases (owner's machine only)")
    parser.add_argument("--json", type=Path, default=ROOT / "mock-phase-report.json")
    parser.add_argument("--markdown", type=Path, default=ROOT / "mock-phase-report.md")
    args = parser.parse_args(argv)

    report = build_report(args.sealed)
    text = json.dumps(report, indent=2, sort_keys=True)
    markdown = render(report)
    args.json.write_text(text + "\n", encoding="utf-8", newline="\n")
    args.markdown.write_text(markdown, encoding="utf-8", newline="\n")
    print(markdown)
    print(JSON_BEGIN)
    print(json.dumps(report, sort_keys=True))
    print(JSON_END)
    return 0


if __name__ == "__main__":
    sys.exit(main())
