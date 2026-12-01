"""Merge a pull request only when every check on it has passed.

    python scripts/merge_on_green.py 12

Why this exists: PR #9 was merged with a red Link check, because a command piped the check watcher through other
tools and the pipe hid its failing exit code. This script never trusts a pipe or an exit code alone:

1. it waits for the checks to finish (``gh pr checks --watch``),
2. it then reads every check's result as JSON and requires each one to be ``pass``,
3. only then does it call ``gh pr merge``.

No checks, a pending check, a failed, cancelled or skipped check, or a ``gh`` error all mean: no merge, exit 1.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from typing import Any

GREEN = "pass"

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


def run_gh(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["gh", *args], check=False, capture_output=True, text=True)


def not_green(checks: Sequence[dict[str, Any]]) -> list[str]:
    """Reasons this set of checks is not green. An empty list means every check passed."""
    if not checks:
        return ["no checks were reported for this pull request"]
    return [f"{check.get('name', '?')}: {check.get('bucket', '?')}" for check in checks if check.get("bucket") != GREEN]


def read_checks(pr: str, run: Runner) -> list[dict[str, Any]]:
    out = run(["pr", "checks", pr, "--json", "name,bucket"])
    try:
        parsed = json.loads(out.stdout or "")
    except ValueError:
        raise RuntimeError(f"could not read the checks (gh exit {out.returncode})") from None
    if not isinstance(parsed, list):
        raise RuntimeError("could not read the checks: unexpected answer from gh")
    return parsed


def merge_on_green(pr: str, run: Runner = run_gh, log: Callable[[str], None] = print) -> int:
    # The watcher's exit code is not what decides: the JSON read below is. It only waits.
    run(["pr", "checks", pr, "--watch", "--interval", "15"])
    try:
        checks = read_checks(pr, run)
    except RuntimeError as exc:
        log(f"NOT MERGED: {exc}")
        return 1
    reasons = not_green(checks)
    if reasons:
        log("NOT MERGED: " + "; ".join(reasons))
        return 1
    log(f"All {len(checks)} checks passed.")
    merged = run(["pr", "merge", pr, "--merge", "--delete-branch"])
    if merged.returncode != 0:
        log(f"NOT MERGED: gh pr merge failed (exit {merged.returncode})")
        return 1
    log(f"Merged pull request {pr}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Merge a pull request only when every check has passed.")
    parser.add_argument("pr", help="pull request number")
    return merge_on_green(parser.parse_args(argv).pr)


if __name__ == "__main__":
    sys.exit(main())
