"""The held-out scorer: refuses a file that does not match the registered hash, and never writes case text."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

from aiplatform import demo
from aiplatform.pipeline.triage import load_cases
from scripts import check_sealed, score_heldout


def _stand_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A stand-in sealed folder: the dev cases under the sealed file's name, with a matching hash file."""
    sealed = tmp_path / "sealed"
    sealed.mkdir()
    target = sealed / score_heldout.SEALED_NAME
    shutil.copyfile(demo.DEV_CASES, target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    hash_file = tmp_path / "sealed.sha256"
    hash_file.write_text(f"{digest}  {score_heldout.SEALED_NAME}\n", encoding="utf-8")
    monkeypatch.setattr(check_sealed, "HASH_FILE", hash_file)
    return sealed


def test_refuses_a_file_that_does_not_match_the_registered_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sealed = _stand_in(tmp_path, monkeypatch)
    with (sealed / score_heldout.SEALED_NAME).open("a", encoding="utf-8") as handle:
        handle.write("\n")
    with pytest.raises(SystemExit, match="does not match"):
        score_heldout.build(sealed)


def test_refuses_a_missing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sealed = _stand_in(tmp_path, monkeypatch)
    (sealed / score_heldout.SEALED_NAME).unlink()
    with pytest.raises(SystemExit, match="missing sealed file"):
        score_heldout.build(sealed)


def test_writes_counts_and_ids_but_no_case_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sealed = _stand_in(tmp_path, monkeypatch)
    out = tmp_path / "out"

    assert score_heldout.main(["--sealed", str(sealed), "--out", str(out)]) == 0

    written = sorted(out.iterdir())
    assert [path.suffix for path in written] == [".json", ".md"]
    text = "".join(path.read_text(encoding="utf-8") for path in written)
    for case in load_cases(demo.DEV_CASES):
        assert case.text not in text
    assert "| `triage-v2` | PASS | 60/60" in text
