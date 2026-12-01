"""The planted-bug list stays valid: every bug still applies to exactly one place, and every guard is covered.

The proofs themselves run in the mutation-proof CI job. These tests catch a refactor that would silently break one.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import mutation_proof
from scripts.mutation_proof import Mutation, Outcome

MUTATIONS = mutation_proof.load_mutations()
REQUIRED_GUARDS = {
    "Tenant isolation",
    "Quota enforcement",
    "Failover",
    "Cache-key isolation",
    "No spend without a cap",
    "Rollback",
    "Output guardrails",
    "Input safety rules",
    "No policy, no service",
}


def test_every_guard_in_the_plan_has_at_least_one_planted_bug() -> None:
    assert REQUIRED_GUARDS <= {mutation.guard for mutation in MUTATIONS}


@pytest.mark.parametrize("mutation", MUTATIONS, ids=lambda m: f"{m.guard}: {m.bug}")
def test_each_planted_bug_applies_to_exactly_one_place(mutation: Mutation) -> None:
    source = (mutation_proof.ROOT / mutation.file).read_text(encoding="utf-8")
    planted = mutation_proof.mutate(source, mutation)
    assert planted != source
    for test in mutation.tests:
        assert (mutation_proof.ROOT / test).is_file()


def test_a_bug_that_matches_nowhere_or_twice_is_refused() -> None:
    base = Mutation("g", "b", "f.py", "x = 1", "x = 2", ("t.py",))
    assert mutation_proof.mutate("x = 1\n", base) == "x = 2\n"
    with pytest.raises(ValueError, match="found 0"):
        mutation_proof.mutate("y = 1\n", base)
    with pytest.raises(ValueError, match="found 2"):
        mutation_proof.mutate("x = 1\nx = 1\n", base)
    same = Mutation("g", "b", "f.py", "x = 1", "x = 1", ("t.py",))
    with pytest.raises(ValueError, match="changes nothing"):
        mutation_proof.mutate("x = 1\n", same)


def test_only_failing_tests_count_as_a_proof() -> None:
    assert mutation_proof.classify(1) == "killed"
    assert mutation_proof.classify(0) == "survived"
    assert mutation_proof.classify(2) == "invalid"  # a collection error is not a failing test
    assert mutation_proof.classify(4) == "invalid"
    assert mutation_proof.classify(mutation_proof.TIMED_OUT) == "invalid"


def test_a_hang_is_reported_as_invalid_and_does_not_stop_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    # On the CI runner one planted bug once hung pytest for 900 s, and the crash lost the whole report.
    import subprocess

    def hang(*args: object, **kwargs: object) -> None:
        raise subprocess.TimeoutExpired(cmd="pytest", timeout=mutation_proof.TIMEOUT_S)

    monkeypatch.setattr(mutation_proof.subprocess, "run", hang)
    code, output = mutation_proof.run_pytest(("tests/test_x.py",), mutation_proof.ROOT)
    assert mutation_proof.classify(code) == "invalid"
    assert "timed out" in output


def test_first_failure_and_report() -> None:
    output = "....F\nFAILED tests/test_x.py::test_guard - assert 1 == 2\n1 failed"
    assert mutation_proof.first_failure(output) == "FAILED tests/test_x.py::test_guard"
    assert mutation_proof.first_failure("all good") == ""
    outcomes = [
        Outcome("Failover", "nothing fails over", "src/a.py", ("tests/t.py",), "killed", 1, "FAILED tests/t.py::t"),
        Outcome("Rollback", "no rollback", "src/b.py", ("tests/u.py",), "survived", 0, ""),
    ]
    report = mutation_proof.render(outcomes, baseline_ok=True)
    assert "Planted bugs caught: **1 of 2**, across 2 guards." in report
    assert "| Rollback | no rollback | `src/b.py` | survived | `(none)` |" in report


def test_prove_restores_the_file_and_reports_a_caught_bug(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "mod.py").write_text("def limit():\n    return 3\n", encoding="utf-8")
    (tmp_path / "tests" / "test_mod.py").write_text(
        "import sys\nsys.path.insert(0, '.')\nimport mod\n\n\ndef test_limit():\n    assert mod.limit() == 3\n",
        encoding="utf-8",
    )
    caught = Mutation("Demo", "limit raised", "mod.py", "return 3", "return 4", ("tests/test_mod.py",))
    outcome = mutation_proof.prove(caught, root=tmp_path)
    assert (outcome.result, outcome.exit_code) == ("killed", 1)
    assert "test_limit" in outcome.first_failure
    assert (tmp_path / "mod.py").read_text(encoding="utf-8") == "def limit():\n    return 3\n"

    harmless = Mutation("Demo", "a comment", "mod.py", "def limit():", "def limit():  # same", ("tests/test_mod.py",))
    assert mutation_proof.prove(harmless, root=tmp_path).result == "survived"
