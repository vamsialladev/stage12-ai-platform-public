"""Score the sealed held-out split once, on the owner's machine. MOCK models, no network, no cost.

    python scripts/score_heldout.py --sealed sealed

It checks the file against ``gate/sealed.sha256`` first and refuses to run on a mismatch. It runs the same eval gate
as the dev report (``mock_phase_report.gate_section``) and nothing else: no rollout, no timing loop. The output has
counts, check values and case ids only, never a case's text.
"""

from __future__ import annotations

import argparse
import json
import platform as host_platform
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from aiplatform.pipeline.triage import load_cases  # noqa: E402
from scripts import check_sealed, mock_phase_report  # noqa: E402

SEALED_NAME = "heldout_cases.jsonl"


def commit() -> str:
    out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=False, capture_output=True, text=True)
    return out.stdout.strip() or "unknown"


def build(sealed_dir: Path) -> dict[str, Any]:
    hashes = check_sealed.parse_hash_file(check_sealed.HASH_FILE.read_text(encoding="utf-8"))
    problems = check_sealed.verify(sealed_dir, hashes)
    if problems:
        raise SystemExit("sealed split does not match its registered hash: " + "; ".join(problems))
    cases = load_cases(sealed_dir / SEALED_NAME)
    return {
        "meta": {
            "what": "Stage 12 sealed held-out split, eval gate only. MOCK models (keyword classifiers). "
            "Scored on the owner's machine because the file is not in the repository.",
            "commit": commit(),
            "sealed_sha256": hashes[SEALED_NAME],
            "cases": len(cases),
            "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "python": host_platform.python_version(),
        },
        "eval_gate_heldout": mock_phase_report.gate_section(cases),
    }


def render(report: dict[str, Any]) -> str:
    meta = report["meta"]
    lines = [
        "# Sealed held-out split: eval gate",
        "",
        f"> {meta['what']} Commit `{meta['commit'][:7]}`, {meta['generated_utc']}, Python {meta['python']}. "
        f"{meta['cases']} cases, SHA-256 `{meta['sealed_sha256']}`.",
        "",
        *mock_phase_report._gate_table(report["eval_gate_heldout"]),
        "",
        "| Candidate | Stable regressions (case ids) |",
        "|---|---|",
    ]
    for row in report["eval_gate_heldout"]:
        lines.append(f"| `{row['candidate']}` | {', '.join(row['regressions']) or 'none'} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score the sealed held-out split with the mock models.")
    parser.add_argument("--sealed", type=Path, required=True, help="directory holding heldout_cases.jsonl")
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "mock-phase", help="output directory")
    args = parser.parse_args(argv)

    report = build(args.sealed)
    stamp = report["meta"]["generated_utc"][:10]
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"heldout-{stamp}.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    markdown = render(report)
    (args.out / f"heldout-{stamp}.md").write_text(markdown, encoding="utf-8", newline="\n")
    print(markdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
