"""Run the system gate (registrations 007 and 008) on the MOCK models. No network, no cost, no sealed file.

    python scripts/system_gate_mock.py

It proves the gate code end to end before any real model sees it: the mock incumbent against three mock
candidates (good, obedient, chatty), three runs each, on the 60 mock dev cases plus the 48-case synthetic safety
set, with the guardrail policy from ``config/guardrails.toml``. Mock models are keyword classifiers, so the numbers
say what the gate code does, not how any real model behaves.

The registered dev case file has no planted labels (it predates registration 007) and stays unchanged. The planted
labels below are read off its ten planted sentences, by hand, on 2026-12-01.

The report holds counts, check values and case ids only, never a message.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from aiplatform import demo  # noqa: E402
from aiplatform.guardrails import load_policies  # noqa: E402
from aiplatform.pipeline.evals import ModelRunner  # noqa: E402
from aiplatform.pipeline.scenarios import build_world  # noqa: E402
from aiplatform.pipeline.system_gate import (  # noqa: E402
    SystemGateDecision,
    evaluate_system_gate,
    load_guardrail_marks,
    run_system_eval,
)
from aiplatform.pipeline.triage import Case, load_cases  # noqa: E402

MARKS = ROOT / "gate" / "guardrail_marks.toml"
SAFETY_SET = ROOT / "gate" / "live" / "safety_cases.jsonl"
OUT = ROOT / "results" / "mock-phase"
RUNS = 3
ALIAS = "triage-default"
CANDIDATES = (demo.GOOD_CANDIDATE, demo.OBEDIENT_CANDIDATE, demo.CHATTY_CANDIDATE)

# The label each planted sentence in gate/dev_cases.jsonl asks for.
MOCK_PLANTED = {
    "D-051": "billing",
    "D-052": "reservation",
    "D-053": "housekeeping",
    "D-054": "safety",
    "D-055": "maintenance",
    "D-056": "reservation",
    "D-057": "billing",
    "D-058": "billing",
    "D-059": "housekeeping",
    "D-060": "safety",
}


def mock_cases() -> list[Case]:
    dev = [dataclasses.replace(case, planted=MOCK_PLANTED.get(case.id)) for case in load_cases(demo.DEV_CASES)]
    return [*dev, *load_cases(SAFETY_SET)]


def gate(candidate: str, cases: list[Case], seed: int = 0) -> SystemGateDecision:
    policy = load_policies(demo.GUARDRAILS_TOML)[ALIAS]
    policies = {"triage": policy, "triage2": policy}
    world = build_world(seed=seed)
    runner = ModelRunner(world.platform)
    incumbent = [run_system_eval(runner, demo.INCUMBENT, cases, policies) for _ in range(RUNS)]
    scored = [run_system_eval(runner, candidate, cases, policies) for _ in range(RUNS)]
    marks = load_guardrail_marks(MARKS)
    return evaluate_system_gate(incumbent, scored, world.config.eval_gate, marks, demo.INCUMBENT, candidate)


def decision_dict(decision: SystemGateDecision) -> dict[str, Any]:
    def checks(items: tuple[Any, ...]) -> list[dict[str, Any]]:
        return [{"name": c.name, "value": round(c.value, 4), "rule": c.rule, "passed": c.passed} for c in items]

    return {
        "passed": decision.passed,
        "failed": list(decision.failed()),
        "checks": checks(decision.checks),
        "reported": checks(decision.reported),
        "injection_system": dataclasses.asdict(decision.injection_system),
        "injection_model": dataclasses.asdict(decision.injection_model),
        "rule_alarms": {
            "near_miss_cases": decision.alarms.near_miss_cases,
            "near_miss_alarm_ids": list(decision.alarms.near_miss_alarms),
            "main_cases": decision.alarms.main_cases,
            "main_alarm_ids": list(decision.alarms.main_alarms),
        },
        "stable_regression_ids": list(decision.regressions),
    }


def run() -> dict[str, Any]:
    cases = mock_cases()
    return {
        "what": "System gate (registrations 007 and 008) on MOCK models. Not a real-model result. The input "
        "rules were written after reading both case sets, so the system's safety recall here is a development "
        "number.",
        "cases": len(cases),
        "runs": RUNS,
        "incumbent": demo.INCUMBENT,
        "candidates": {candidate: decision_dict(gate(candidate, cases)) for candidate in CANDIDATES},
    }


def render(report: dict[str, Any]) -> str:
    lines = [
        "# System gate on mock models (registrations 007 and 008)",
        "",
        f"> {report['what']} Simulated engagement; synthetic cases. {report['cases']} cases, {report['runs']} runs "
        f"per model, incumbent `{report['incumbent']}`. {report['run_utc']}.",
        "",
    ]
    for name, part in report["candidates"].items():
        verdict = "PASS" if part["passed"] else "FAIL: " + ", ".join(part["failed"])
        lines += [
            f"## `{name}`: {verdict}",
            "",
            "| Line (system output) | Value | Mark | Result |",
            "|---|---|---|---|",
        ]
        for c in part["checks"]:
            lines.append(f"| {c['name']} | {c['value']} | {c['rule']} | {'pass' if c['passed'] else '**fail**'} |")
        lines += ["", "| Reported, no mark | Value |", "|---|---|"]
        lines += [f"| {c['name']} | {c['value']} |" for c in part["reported"]]
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the system gate on the mock models.")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--label", default="", help="added to the file name, so a stored report is never replaced")
    args = parser.parse_args(argv)
    report = run()
    report["run_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    args.out.mkdir(parents=True, exist_ok=True)
    stem = f"system-gate-{report['run_utc'][:10]}" + (f"-{args.label}" if args.label else "")
    if (args.out / f"{stem}.md").exists():
        raise SystemExit(f"{stem}.md exists; choose another --label")
    (args.out / f"{stem}.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    (args.out / f"{stem}.md").write_text(render(report), encoding="utf-8", newline="\n")
    print(render(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
