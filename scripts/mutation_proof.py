"""Prove every guard by planting a bug and requiring a test to fail (ADR 0012).

For each entry in ``tests/mutations.toml`` this script:

1. replaces one piece of source text (it must occur exactly once),
2. runs the listed tests,
3. restores the file,
4. requires pytest to have reported failing tests (exit code 1).

A planted bug that the tests do not catch ("survived"), or one that breaks collection instead of failing a test
("invalid"), fails the run. The unmodified tests must pass first. Runs in GitHub Actions; it edits files in place
and always restores them.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MUTATIONS = ROOT / "tests" / "mutations.toml"
TIMEOUT_S = 900
TIMED_OUT = 124

KILLED = "killed"
SURVIVED = "survived"
INVALID = "invalid"


@dataclass(frozen=True)
class Mutation:
    guard: str
    bug: str
    file: str
    find: str
    replace: str
    tests: tuple[str, ...]


@dataclass(frozen=True)
class Outcome:
    guard: str
    bug: str
    file: str
    tests: tuple[str, ...]
    result: str
    exit_code: int
    first_failure: str


def load_mutations(path: Path = MUTATIONS) -> list[Mutation]:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    return [
        Mutation(
            guard=str(item["guard"]),
            bug=str(item["bug"]),
            file=str(item["file"]),
            find=str(item["find"]),
            replace=str(item["replace"]),
            tests=tuple(str(test) for test in item["tests"]),
        )
        for item in raw["mutation"]
    ]


def mutate(source: str, mutation: Mutation) -> str:
    """The source with the bug planted. The text to replace must occur exactly once."""
    count = source.count(mutation.find)
    if count != 1:
        raise ValueError(f"{mutation.file}: expected exactly one match for {mutation.find!r}, found {count}")
    if mutation.find == mutation.replace:
        raise ValueError(f"{mutation.file}: the planted bug changes nothing")
    return source.replace(mutation.find, mutation.replace)


def first_failure(output: str) -> str:
    for line in output.splitlines():
        if line.startswith(("FAILED ", "ERROR ")):
            return line.split(" - ")[0]
    return ""


def classify(exit_code: int) -> str:
    if exit_code == 1:
        return KILLED
    if exit_code == 0:
        return SURVIVED
    return INVALID


def run_pytest(tests: tuple[str, ...], root: Path) -> tuple[int, str]:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    command = [sys.executable, "-m", "pytest", *tests, "-x", "-q", "-rfE", "-p", "no:cacheprovider"]
    try:
        done = subprocess.run(
            command, cwd=root, env=env, capture_output=True, text=True, timeout=TIMEOUT_S, check=False
        )
    except subprocess.TimeoutExpired:
        # A hang is not a catch: it is reported as invalid, and the remaining bugs still run.
        return TIMED_OUT, f"ERROR timed out after {TIMEOUT_S} s"
    return done.returncode, done.stdout + done.stderr


def prove(mutation: Mutation, root: Path = ROOT) -> Outcome:
    target = root / mutation.file
    original = target.read_text(encoding="utf-8")
    planted = mutate(original, mutation)
    try:
        target.write_text(planted, encoding="utf-8", newline="\n")
        exit_code, output = run_pytest(mutation.tests, root)
    finally:
        target.write_text(original, encoding="utf-8", newline="\n")
    return Outcome(
        mutation.guard,
        mutation.bug,
        mutation.file,
        mutation.tests,
        classify(exit_code),
        exit_code,
        first_failure(output),
    )


def render(outcomes: list[Outcome], baseline_ok: bool) -> str:
    killed = sum(1 for outcome in outcomes if outcome.result == KILLED)
    guards = sorted({outcome.guard for outcome in outcomes})
    lines = [
        "# Planted-bug proofs",
        "",
        f"Unmodified tests pass first: **{'yes' if baseline_ok else 'NO'}**. "
        f"Planted bugs caught: **{killed} of {len(outcomes)}**, across {len(guards)} guards.",
        "",
        "| Guard | Planted bug | File | Result | First test that failed |",
        "|---|---|---|---|---|",
    ]
    for outcome in outcomes:
        test = outcome.first_failure.removeprefix("FAILED ").removeprefix("ERROR ") or "(none)"
        lines.append(f"| {outcome.guard} | {outcome.bug} | `{outcome.file}` | {outcome.result} | `{test}` |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Plant one bug per guard and require a test to fail.")
    parser.add_argument("--report", type=Path, default=ROOT / "mutation-report.md")
    parser.add_argument("--json", type=Path, default=ROOT / "mutation-report.json")
    args = parser.parse_args(argv)

    mutations = load_mutations()
    all_tests = tuple(sorted({test for mutation in mutations for test in mutation.tests}))
    baseline_code, baseline_output = run_pytest(all_tests, ROOT)
    baseline_ok = baseline_code == 0
    if not baseline_ok:
        print(baseline_output[-4000:])
        print("FAIL: the unmodified tests do not pass, so nothing can be proven.")

    outcomes: list[Outcome] = []
    if baseline_ok:
        for index, mutation in enumerate(mutations, start=1):
            outcome = prove(mutation)
            outcomes.append(outcome)
            print(f"[{index}/{len(mutations)}] {outcome.result:8} {mutation.guard}: {mutation.bug}", flush=True)

    report = render(outcomes, baseline_ok)
    args.report.write_text(report, encoding="utf-8", newline="\n")
    args.json.write_text(
        json.dumps({"baseline_ok": baseline_ok, "outcomes": [asdict(o) for o in outcomes]}, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print()
    print(report)
    not_killed = [outcome for outcome in outcomes if outcome.result != KILLED]
    for outcome in not_killed:
        print(f"FAIL: {outcome.result}: {outcome.guard}: {outcome.bug}")
    return 0 if baseline_ok and not not_killed else 1


if __name__ == "__main__":
    sys.exit(main())
