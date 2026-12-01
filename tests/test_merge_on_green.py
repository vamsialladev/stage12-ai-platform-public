"""Guard: merge on green. A failing check can never be hidden by a pipe or an exit code (PR #9's mistake)."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from scripts import merge_on_green as mog

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


class FakeGh:
    """Stands in for the ``gh`` command. The watcher always exits 0, as it did behind the pipe in PR #9."""

    def __init__(self, checks: object, merge_exit: int = 0, raw: str | None = None) -> None:
        self.stdout = raw if raw is not None else json.dumps(checks)
        self.merge_exit = merge_exit
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        if "--watch" in args:
            return subprocess.CompletedProcess(args, 0, "", "")
        if args[:2] == ["pr", "checks"]:
            return subprocess.CompletedProcess(args, 0, self.stdout, "")
        return subprocess.CompletedProcess(args, self.merge_exit, "", "")

    @property
    def merged(self) -> bool:
        return any(call[:2] == ["pr", "merge"] for call in self.calls)


def check(name: str, bucket: str) -> dict[str, str]:
    return {"name": name, "bucket": bucket}


def test_all_green_is_merged() -> None:
    gh = FakeGh([check("Lint", "pass"), check("Tests", "pass")])
    lines: list[str] = []
    assert mog.merge_on_green("12", gh, lines.append) == 0
    assert gh.merged
    assert gh.calls[-1] == ["pr", "merge", "12", "--merge", "--delete-branch"]
    assert lines[0] == "All 2 checks passed."


@pytest.mark.parametrize("bucket", ["fail", "pending", "cancel", "skipping", ""])
def test_one_check_that_did_not_pass_blocks_the_merge(bucket: str) -> None:
    # The case from PR #9: nine checks green, Link check red, and a watcher whose exit code said nothing.
    gh = FakeGh([check("Lint", "pass"), check("Link check", bucket), check("Tests", "pass")])
    lines: list[str] = []
    assert mog.merge_on_green("9", gh, lines.append) == 1
    assert not gh.merged
    assert lines == [f"NOT MERGED: Link check: {bucket}"]


def test_no_checks_at_all_blocks_the_merge() -> None:
    gh = FakeGh([])
    assert mog.merge_on_green("9", gh, lambda _: None) == 1
    assert not gh.merged


@pytest.mark.parametrize("raw", ["", "not json", '{"name": "Lint"}'])
def test_an_unreadable_answer_blocks_the_merge(raw: str) -> None:
    gh = FakeGh(None, raw=raw)
    lines: list[str] = []
    assert mog.merge_on_green("9", gh, lines.append) == 1
    assert not gh.merged
    assert lines[0].startswith("NOT MERGED: could not read the checks")


def test_a_failed_merge_command_is_reported() -> None:
    gh = FakeGh([check("Lint", "pass")], merge_exit=1)
    assert mog.merge_on_green("12", gh, lambda _: None) == 1


def test_the_results_are_read_after_the_wait_and_before_the_merge() -> None:
    gh = FakeGh([check("Lint", "pass")])
    mog.merge_on_green("12", gh, lambda _: None)
    assert ["--watch" in call for call in gh.calls] == [True, False, False]
    assert gh.calls[1] == ["pr", "checks", "12", "--json", "name,bucket"]


def test_main_takes_the_number(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def fake(pr: str) -> int:
        seen.append(pr)
        return 0

    monkeypatch.setattr(mog, "merge_on_green", fake)
    assert mog.main(["12"]) == 0
    assert seen == ["12"]


# --- the workflow itself -------------------------------------------------------------------------------------


def test_every_ci_step_runs_with_pipefail() -> None:
    # GitHub Actions adds "-o pipefail" only when the shell is named. Without this block a step such as
    # "pytest | tee out.txt" would pass when pytest fails.
    assert re.search(r"^defaults:\n  run:\n    shell: bash\n", WORKFLOW, flags=re.MULTILINE)
    # No step may choose another shell.
    assert set(re.findall(r"^\s+shell:\s*(\S+)", WORKFLOW, flags=re.MULTILINE)) == {"bash"}


def test_ci_proves_pipefail_on_every_run() -> None:
    # A step in the Lint job pipes a failing command and requires the step's shell to see the failure.
    assert "(false | cat)" in WORKFLOW
