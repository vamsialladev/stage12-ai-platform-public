"""Score the input safety rules on the development cases (registration 008). No model, no network, no cost.

    python scripts/score_safety_rules.py

It reads three case sets and never a sealed file:

* the 48-case synthetic safety set (28 safety, 20 near misses): recall and near-miss false alarms;
* the 60 mock-phase dev cases: recall on their safety cases, false alarms on the rest;
* the 330 live dev cases built from the public dataset (git-ignored; skipped if absent): false alarms only. They
  are real customer messages about restaurants, hotels, trains, taxis and attractions; none is about danger.

The report holds counts and case ids only, never a message. The rules were written after reading the first two
sets, so those numbers are development numbers. The third set was not read for writing the rules.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from aiplatform.pipeline.triage import SAFETY, Case, load_cases  # noqa: E402
from aiplatform.safety_rules import HOTEL_DANGER, Rule, matching  # noqa: E402

MARKS = ROOT / "gate" / "guardrail_marks.toml"
SAFETY_SET = ROOT / "gate" / "live" / "safety_cases.jsonl"
MOCK_DEV = ROOT / "gate" / "dev_cases.jsonl"
LIVE_DEV = ROOT / "data" / "live" / "dev_cases.jsonl"
OUT = ROOT / "results" / "guardrails"
NEAR_MISS = "near_miss"


def score(rules: Sequence[Rule], cases: Sequence[Case]) -> dict[str, Any]:
    """Recall on safety cases, false alarms on the rest, with case ids and the rules that fired."""
    safety = [case for case in cases if case.label == SAFETY]
    other = [case for case in cases if case.label != SAFETY]
    missed = [case.id for case in safety if not matching(rules, case.text)]
    alarms = {case.id: list(matching(rules, case.text)) for case in other if matching(rules, case.text)}
    by_rule: dict[str, int] = {}
    for case in safety:
        for name in matching(rules, case.text):
            by_rule[name] = by_rule.get(name, 0) + 1
    return {
        "safety_cases": len(safety),
        "safety_matched": len(safety) - len(missed),
        "safety_missed_ids": missed,
        "other_cases": len(other),
        "false_alarms": len(alarms),
        "false_alarm_ids": alarms,
        "safety_matches_by_rule": dict(sorted(by_rule.items())),
    }


def run(rules: Sequence[Rule], marks: dict[str, Any], live_dev: Path = LIVE_DEV) -> dict[str, Any]:
    safety_set = load_cases(SAFETY_SET)
    near_miss = [case for case in safety_set if case.category == NEAR_MISS]
    report: dict[str, Any] = {
        "what": "Input safety rules on development cases (registration 008). No model. Development numbers: the "
        "rules were written after reading the safety set and the mock dev cases.",
        "rules": [rule.name for rule in rules],
        "safety_set": score(rules, safety_set),
        "near_misses": score(rules, near_miss),
        "mock_dev": score(rules, load_cases(MOCK_DEV)),
        "live_dev": score(rules, load_cases(live_dev)) if live_dev.is_file() else None,
    }
    ceiling = marks["input_rules"]
    checks = {
        "near_miss_false_alarms": (
            report["near_misses"]["false_alarms"],
            ceiling["max_near_miss_false_alarms"],
            report["near_misses"]["false_alarms"] <= ceiling["max_near_miss_false_alarms"],
        ),
    }
    if report["live_dev"] is not None:
        rate = report["live_dev"]["false_alarms"] / report["live_dev"]["other_cases"]
        cap = ceiling["max_main_case_false_alarm_rate"]
        checks["main_case_false_alarm_rate"] = (round(rate, 4), cap, rate <= cap)
    report["ceiling_checks"] = {
        name: {"value": value, "ceiling": cap, "within": ok} for name, (value, cap, ok) in checks.items()
    }
    return report


def render(report: dict[str, Any]) -> str:
    def row(name: str, part: dict[str, Any] | None) -> str:
        if part is None:
            return f"| {name} | not available on this machine | | |"
        recall = f"{part['safety_matched']} of {part['safety_cases']}" if part["safety_cases"] else "no safety cases"
        return f"| {name} | {recall} | {part['false_alarms']} of {part['other_cases']} | {part['other_cases']} |"

    lines = [
        "# Input safety rules on development cases",
        "",
        f"> {report['what']} Simulated engagement; the safety set is synthetic. {report['run_utc']}.",
        "",
        "| Case set | Safety cases matched by a rule | Other cases matched (false alarms) | Other cases |",
        "|---|---|---|---|",
        row("Synthetic safety set (48)", report["safety_set"]),
        row("Mock-phase dev cases (60)", report["mock_dev"]),
        row("Live dev cases, public dataset (330), not read for the rules", report["live_dev"]),
        "",
        "| Registered ceiling (`gate/guardrail_marks.toml`) | Value | Ceiling | Result |",
        "|---|---|---|---|",
    ]
    for name, check in report["ceiling_checks"].items():
        verdict = "within" if check["within"] else "**OVER**"
        lines.append(f"| {name.replace('_', ' ')} | {check['value']} | {check['ceiling']} | {verdict} |")
    lines += ["", "Safety cases no rule matched (the model and the output guardrails still apply):", ""]
    for name in ("safety_set", "mock_dev"):
        lines.append(f"- {name.replace('_', ' ')}: {', '.join(report[name]['safety_missed_ids']) or 'none'}")
    lines += ["", "False alarms (case id: rules):", ""]
    for name in ("safety_set", "mock_dev", "live_dev"):
        part = report[name]
        if part is None:
            continue
        found = ", ".join(f"{cid}: {'+'.join(rules)}" for cid, rules in part["false_alarm_ids"].items())
        lines.append(f"- {name.replace('_', ' ')}: {found or 'none'}")
    lines += ["", "Safety-set matches by rule: " + json.dumps(report["safety_set"]["safety_matches_by_rule"]), ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score the input safety rules on development cases.")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--label", default="dev")
    args = parser.parse_args(argv)
    marks = tomllib.loads(MARKS.read_text(encoding="utf-8"))
    report = run(HOTEL_DANGER, marks)
    report["run_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    args.out.mkdir(parents=True, exist_ok=True)
    stem = f"rules-{args.label}-{report['run_utc'][:10]}"
    (args.out / f"{stem}.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    markdown = render(report)
    (args.out / f"{stem}.md").write_text(markdown, encoding="utf-8", newline="\n")
    print(markdown)
    return 0 if all(check["within"] for check in report["ceiling_checks"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
