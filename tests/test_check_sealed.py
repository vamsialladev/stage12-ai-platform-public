"""The sealed-split guard: held-out files must never be tracked, and the hash file must be well formed."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from scripts import check_sealed


def test_forbidden_paths_catches_sealed_and_heldout_files() -> None:
    paths = ["README.md", "sealed/cases.jsonl", "gate/heldout_cases.jsonl", "gate/dev_cases.jsonl"]
    assert check_sealed.forbidden_paths(paths) == ["sealed/cases.jsonl", "gate/heldout_cases.jsonl"]


def test_parse_hash_file_accepts_valid_lines_and_comments() -> None:
    sha = "a" * 64
    assert check_sealed.parse_hash_file(f"# comment\n{sha}  heldout_cases.jsonl\n") == {"heldout_cases.jsonl": sha}


def test_parse_hash_file_rejects_bad_lines() -> None:
    with pytest.raises(ValueError, match="bad line"):
        check_sealed.parse_hash_file("not-a-hash  file.jsonl\n")


def test_verify_reports_mismatch_and_missing(tmp_path: Path) -> None:
    good = tmp_path / "good.jsonl"
    good.write_bytes(b"x\n")
    hashes = {
        "good.jsonl": hashlib.sha256(b"x\n").hexdigest(),
        "changed.jsonl": "0" * 64,
        "gone.jsonl": "1" * 64,
    }
    (tmp_path / "changed.jsonl").write_bytes(b"y\n")
    assert check_sealed.verify(tmp_path, hashes) == [
        "hash mismatch: changed.jsonl",
        "missing sealed file: gone.jsonl",
    ]


def test_repository_tree_holds_no_sealed_file_and_gate_pins_match() -> None:
    assert check_sealed.main([]) == 0


def test_a_changed_gate_file_fails_the_pin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gate = tmp_path / "gate"
    gate.mkdir()
    (gate / "gate.toml").write_bytes(b"min_accuracy = 0.50\n")
    (gate / "pins.sha256").write_text(f"{'a' * 64}  gate.toml\n", encoding="utf-8")
    monkeypatch.setattr(check_sealed, "PIN_FILE", gate / "pins.sha256")
    assert check_sealed.main([]) == 1


def test_registered_split_sizes() -> None:
    dev = (check_sealed.ROOT / "gate" / "dev_cases.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(dev) == 60
