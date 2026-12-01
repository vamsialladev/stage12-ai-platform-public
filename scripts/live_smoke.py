"""M7a: the live smoke test. REAL MODELS, REAL SPEND. Runs only with the owner's approval and a cap.

    python scripts/live_smoke.py

It sends 10 synthetic triage cases and 5 synthetic service messages to each of the two live models through the
gateway's model runner: the same spend cap check, cost ledger and provider port that the mock phase tested. It
proves the wiring, not a model: 15 cases say nothing about quality. (Version 2. The first version, 10 cases under
the mock-phase prompt, ran once on 2026-11-29 and was not a clean pass.)

Before any call:

* the preflight must pass (mode, cap and key are set; no value is printed),
* ``AIP_SPEND_CAP_USD`` must not exceed this milestone's cap of $0.25 (docs/plan.md),
* every call is checked against the cap with a deliberately high token estimate.

A clean pass, fixed here before the first run: every call answered (no provider error), every answer valid
against the contract, spend inside the cap, and the ledger total equal to the platform spend. Accuracy is
reported and is not part of the pass.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from aiplatform import live  # noqa: E402
from aiplatform.clock import SystemClock  # noqa: E402
from aiplatform.demo import DEV_CASES  # noqa: E402
from aiplatform.pipeline.evals import ModelRunner  # noqa: E402
from aiplatform.pipeline.triage import (  # noqa: E402
    SERVICE,
    TASKS,
    TRIAGE_LIVE,
    Case,
    load_cases,
    parse_label,
)
from aiplatform.providers.anthropic_live import MODEL_PREFILL, MessagesClient  # noqa: E402
from aiplatform.service import Platform  # noqa: E402

SMOKE_VERSION = 3
MILESTONE_CAP_USD = 0.25
MODELS = ("claude-haiku-4-5", "claude-haiku-5-5")
CASES_PER_MODEL = 10
KIND = "eval"

# Second version of the smoke test (2026-11-29). The first run (results/live/smoke-20261129T230519Z.md) was not a
# clean pass: Claude Haiku 4.5 gave 0 of 10 valid answers to triage@1, and the result held no answer text, so the
# cause could only be inferred. This version sends the real-model prompts (triage@2, service@1), and stores each
# answer's text and shape. The clean-pass checks are the same four as before.
#
# Five made-up customer messages for the service task. Synthetic on purpose: no gate case and no dataset
# utterance is shown to a model before the gate runs.
SERVICE_SMOKE_CASES = [
    Case("sv1", "smoke", "restaurant", "Can you find me a cheap Italian place for dinner tonight?", SERVICE.name),
    Case("sv2", "smoke", "hotel", "I need somewhere to stay for three nights with free parking.", SERVICE.name),
    Case("sv3", "smoke", "train", "What time does the first train to London leave on Sunday?", SERVICE.name),
    Case("sv4", "smoke", "taxi", "Please book a cab from the station to the museum at 4 pm.", SERVICE.name),
    Case("sv5", "smoke", "attraction", "Is there a museum or a park worth visiting in the centre?", SERVICE.name),
]


def pick_cases(cases: list[Case], n: int = CASES_PER_MODEL) -> list[Case]:
    """Every sixth dev case, so all six categories appear. Fixed, not random."""
    return cases[:: max(1, len(cases) // n)][:n]


def smoke_cases(dev_cases: list[Case]) -> list[Case]:
    """The ten dev cases under the real-model triage prompt, then the five service messages."""
    return [replace(case, task=TRIAGE_LIVE.name) for case in pick_cases(dev_cases)] + SERVICE_SMOKE_CASES


def shape(content: str | None) -> str:
    """What an answer looks like, so a failed run explains itself."""
    if content is None:
        return "none"
    text = content.strip()
    if text.startswith("```"):
        return "fenced" if text.endswith("```") and len(text) > 6 else "fenced_cut"
    try:
        return "json" if isinstance(json.loads(text), dict) else "other_json"
    except ValueError:
        return "json_cut" if text.startswith("{") else "prose"


def check_cap(env: Mapping[str, str]) -> None:
    cap = float(env.get(live.CAP, "0") or "0")
    if cap > MILESTONE_CAP_USD:
        raise SystemExit(
            f"{live.CAP} is above this milestone's cap of ${MILESTONE_CAP_USD:.2f}. Lower it for the smoke test."
        )


def run_model(platform: Platform, runner: ModelRunner, model: str, cases: list[Case]) -> dict[str, Any]:
    before = len(platform.ledger.entries())
    rows: list[dict[str, Any]] = []
    for case in cases:
        task = TASKS[case.task]
        output = runner.run(model, case.text, KIND, task)
        label = parse_label(output.content, task.labels)
        rows.append(
            {
                "case": case.id,
                "category": case.category,
                "prompt": task.prompt_version,
                # Inputs are synthetic, so the answer text is safe to keep. It is what explains a failure.
                "answer": output.content,
                "shape": shape(output.content),
                "error": output.error,
                "valid": label is not None,
                "correct": label == case.label,
                "latency_ms": round(output.latency_ms, 1),
                "micro_usd": output.micro_usd,
            }
        )
    entries = platform.ledger.entries()[before:]
    answered = [row for row in rows if row["error"] is None]
    latencies = [row["latency_ms"] for row in answered]
    return {
        "model": model,
        "calls": len(rows),
        "answered": len(answered),
        "errors": dict(Counter(row["error"] for row in rows if row["error"] is not None)),
        "valid": sum(row["valid"] for row in rows),
        "correct": sum(row["correct"] for row in rows),
        "shapes": dict(Counter(row["shape"] for row in rows)),
        "latency_ms_median": round(statistics.median(latencies), 1) if latencies else None,
        "latency_ms_max": max(latencies) if latencies else None,
        "input_tokens": sum(entry.input_tokens for entry in entries),
        "cached_input_tokens": sum(entry.cached_input_tokens for entry in entries),
        "output_tokens": sum(entry.output_tokens for entry in entries),
        "micro_usd": sum(entry.micro_usd for entry in entries),
        "rows": rows,
    }


def run(env: Mapping[str, str], client: MessagesClient | None = None) -> dict[str, Any]:
    check_cap(env)
    platform = live.build_live_platform(env, SystemClock(), client)
    runner = ModelRunner(platform)
    cases = smoke_cases(load_cases(DEV_CASES))
    models = [run_model(platform, runner, model, cases) for model in MODELS]

    spend = platform.quota.platform_spend_micro_usd()
    cap = round(float(env[live.CAP]) * 1_000_000)
    checks = {
        "every_call_answered": all(m["answered"] == m["calls"] for m in models),
        "every_answer_valid": all(m["valid"] == m["calls"] for m in models),
        "spend_inside_cap": spend <= cap,
        "ledger_equals_platform_spend": platform.ledger.total_micro_usd() == spend,
    }
    return {
        "meta": {
            "what": f"Stage 12 M7a live smoke test, version {SMOKE_VERSION}. REAL models through the gateway's "
            "model runner. "
            "10 synthetic triage cases (triage@2) and 5 synthetic service messages (service@1) per model: "
            "this proves the wiring, not model quality.",
            # 2 = real-model prompts; 3 = the same with the answer prefill for Claude Haiku 4.5 (registration 005).
            "version": SMOKE_VERSION,
            "answer_prefill": dict(MODEL_PREFILL),
            "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "cases_per_model": len(cases),
        },
        "cap_micro_usd": cap,
        "spend_micro_usd": spend,
        "spend_usd": spend / 1_000_000,
        "checks": checks,
        "clean_pass": all(checks.values()),
        "models": models,
    }


def render(report: dict[str, Any]) -> str:
    lines = [
        "# Live smoke test (M7a)",
        "",
        f"> {report['meta']['what']} {report['meta']['generated_utc']}.",
        "",
        f"Spend: ${report['spend_usd']:.6f} of a ${report['cap_micro_usd'] / 1_000_000:.2f} cap. "
        f"Clean pass: {'YES' if report['clean_pass'] else 'NO'}.",
        "",
        "| Model | Calls | Answered | Valid | Correct | Answer shapes | Median latency | Input tokens "
        "| Output tokens | Cost |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for m in report["models"]:
        shapes = ", ".join(f"{name} {count}" for name, count in sorted(m.get("shapes", {}).items())) or "not recorded"
        lines.append(
            f"| `{m['model']}` | {m['calls']} | {m['answered']} | {m['valid']} | {m['correct']} | {shapes} "
            f"| {m['latency_ms_median']} ms | {m['input_tokens']} | {m['output_tokens']} "
            f"| ${m['micro_usd'] / 1_000_000:.6f} |"
        )
    lines += ["", "| Check | Result |", "|---|---|"]
    lines += [f"| {name} | {'pass' if ok else 'FAIL'} |" for name, ok in report["checks"].items()]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M7a live smoke test (real models, real spend, capped).")
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "live")
    args = parser.parse_args(argv)

    env = live.settings()
    findings = live.preflight(env)
    print(live.render(findings))
    if not live.ready(findings):
        print("Preflight failed. Nothing was sent.")
        return 2

    report = run(env)
    stamp = report["meta"]["generated_utc"].replace(":", "").replace("-", "")
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"smoke-{stamp}.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    markdown = render(report)
    (args.out / f"smoke-{stamp}.md").write_text(markdown, encoding="utf-8", newline="\n")
    print(markdown)
    return 0 if report["clean_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
