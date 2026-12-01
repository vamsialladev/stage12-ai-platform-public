"""Guard: nothing sealed, secret or private reaches the public repository. No network; temporary folders only."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest

from scripts import check_public_tree as check
from scripts import export_public


def clean_tree(root: Path) -> Path:
    (root / "gate").mkdir(parents=True)
    (root / "gate" / "sealed.sha256").write_text("a" * 64 + "  heldout_cases.jsonl\n", encoding="utf-8")
    (root / "README.md").write_text("Contact: vamsialla.dev@gmail.com\n", encoding="utf-8")
    results = root / "results"
    results.mkdir()
    # Ids alone, as a held-out report names them, are allowed.
    (results / "heldout.json").write_text(json.dumps({"regressions": ["H-007", "lh012"]}), encoding="utf-8")
    (root / "gate" / "dev_cases.jsonl").write_text(
        json.dumps({"id": "D-001", "text": "The tap drips.", "label": "maintenance"}) + "\n", encoding="utf-8"
    )
    return root


def test_a_clean_tree_passes(tmp_path: Path) -> None:
    assert check.problems(clean_tree(tmp_path)) == []
    assert check.main([str(tmp_path)]) == 0


@pytest.mark.parametrize(
    "path",
    [
        "sealed/heldout_cases.jsonl",
        "copy/live_heldout_cases.jsonl",
        "data/live/dev_cases.jsonl",
        ".env",
        "x/.env.local",
        "id.pem",
    ],
)
def test_a_forbidden_path_fails(tmp_path: Path, path: str) -> None:
    root = clean_tree(tmp_path)
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_text("{}\n", encoding="utf-8")
    assert check.problems(root) == [f"{path}: forbidden path"]


def test_env_example_is_allowed(tmp_path: Path) -> None:
    root = clean_tree(tmp_path)
    (root / ".env.example").write_text("ANTHROPIC_API_KEY=\n", encoding="utf-8")
    assert check.problems(root) == []


def test_a_sealed_file_under_another_name_fails_by_its_hash(tmp_path: Path) -> None:
    root = clean_tree(tmp_path)
    secret = b'{"id": "Q-1", "text": "renamed"}\n'
    (root / "gate" / "sealed.sha256").write_text(hashlib.sha256(secret).hexdigest() + "  x.jsonl\n", encoding="utf-8")
    (root / "notes.txt").write_bytes(secret)
    assert check.problems(root) == ["notes.txt: same bytes as a sealed file"]


@pytest.mark.parametrize("case_id", ["H-012", "lh007", "lhi003"])
def test_a_sealed_case_record_fails_wherever_it_sits(tmp_path: Path, case_id: str) -> None:
    root = clean_tree(tmp_path)
    record = {"id": case_id, "text": "a sealed message", "label": "taxi"}
    (root / "results" / "copy.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    (root / "results" / "nested.json").write_text(json.dumps({"cases": [record]}), encoding="utf-8")
    assert check.problems(root) == [
        "results/copy.jsonl: 1 sealed case record(s)",
        "results/nested.json: 1 sealed case record(s)",
    ]


def test_dev_case_records_are_allowed(tmp_path: Path) -> None:
    root = clean_tree(tmp_path)
    rows = [{"id": i, "text": "fine", "label": "taxi"} for i in ("ld001", "ldi002", "ls03", "ln04", "D-05")]
    (root / "gate" / "more.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    assert check.problems(root) == []


def test_a_key_shaped_string_fails_unless_its_test_line_is_marked(tmp_path: Path) -> None:
    root = clean_tree(tmp_path)
    key = "sk-ant-" + "q" * 30
    (root / "leak.py").write_text(f'KEY = "{key}"\n', encoding="utf-8")
    (root / "test_x.py").write_text(f'KEY = "{key}"  # fake-secret\n', encoding="utf-8")
    assert check.problems(root) == ["leak.py: a string shaped like a key or token"]


def test_an_email_not_on_the_public_list_fails_without_printing_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = clean_tree(tmp_path)
    private = "someone.private" + "@mail.test"  # built here, so this test file itself holds no address
    (root / "notes.md").write_text(f"Reach me at {private} or noreply@anthropic.com\n", encoding="utf-8")
    (root / "test_y.py").write_text(f'ADDRESS = "{private}"  # fake-secret\n', encoding="utf-8")
    assert check.problems(root) == ["notes.md: 1 email address(es) not on the public list"]
    assert check.main([str(root)]) == 1
    assert "someone.private" not in capsys.readouterr().out


def test_the_committed_tree_of_this_repository_exports_clean(tmp_path: Path) -> None:
    # The whole check, on exactly what the export would publish from HEAD. A first trial export failed on two test
    # fixtures that this test did not yet look at.
    out = tmp_path / "export"
    assert export_public.export(out, export_public.committed_tree(), "HEAD") == []
    assert (out / "PUBLIC_EXPORT.json").is_file() and not (out / "docs" / "session-handoff.md").exists()


def test_the_export_refuses_a_link_to_a_file_it_leaves_out(tmp_path: Path) -> None:
    # The first public push failed its link check: the README linked to docs/session-handoff.md.
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name, body in (
            ("README.md", b"See [notes](docs/session-handoff.md) and [plan](docs/plan.md).\n"),
            (
                "docs/other.md",
                b"[back](../docs/session-handoff.md#top) [web](https://example.com/session-handoff.md)\n",
            ),
            ("docs/session-handoff.md", b"internal notes\n"),
            ("gate/sealed.sha256", b"a" * 64 + b"  x.jsonl\n"),
        ):
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    assert export_public.export(tmp_path / "out", buffer.getvalue(), "abc123") == [
        "README.md: links to docs/session-handoff.md, which the export leaves out",
        "docs/other.md: links to docs/session-handoff.md, which the export leaves out",
    ]


def test_the_export_leaves_out_working_notes_and_refuses_a_dirty_result(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name, body in (
            ("README.md", b"Public.\n"),
            ("docs/session-handoff.md", b"internal notes\n"),
            ("gate/sealed.sha256", b"a" * 64 + b"  x.jsonl\n"),
        ):
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    clean = tmp_path / "clean"
    assert export_public.export(clean, buffer.getvalue(), "abc123") == []
    assert not (clean / "docs" / "session-handoff.md").exists()
    assert json.loads((clean / "PUBLIC_EXPORT.json").read_text(encoding="utf-8"))["source_commit"] == "abc123"

    dirty = io.BytesIO()
    with tarfile.open(fileobj=dirty, mode="w") as tar:
        body = b'{"id": "H-001", "text": "sealed"}\n'
        info = tarfile.TarInfo("results/leak.jsonl")
        info.size = len(body)
        tar.addfile(info, io.BytesIO(body))
    assert export_public.export(tmp_path / "dirty", dirty.getvalue(), "abc123") == [
        "results/leak.jsonl: 1 sealed case record(s)"
    ]
    with pytest.raises(SystemExit, match="not empty"):
        export_public.export(clean, buffer.getvalue(), "abc123")
