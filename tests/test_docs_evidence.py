"""A row marked "Built" in the threat model or the governance table must name evidence that exists.

A reference looks like ``tests/test_x.py::test_name``. This test fails when a named test is renamed or removed,
so a "Built" row can never point at nothing.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCS = [ROOT / "docs" / "threat-model.md", ROOT / "docs" / "governance.md"]
REFERENCE = re.compile(r"`(tests/test_\w+\.py)::(test_\w+)`")


def references() -> list[tuple[str, str, str]]:
    found: list[tuple[str, str, str]] = []
    for doc in DOCS:
        for path, name in REFERENCE.findall(doc.read_text(encoding="utf-8")):
            found.append((doc.name, path, name))
    return sorted(set(found))


REFERENCES = references()


def test_the_documents_name_evidence() -> None:
    assert len(REFERENCES) >= 25
    assert {doc for doc, _, _ in REFERENCES} == {"threat-model.md", "governance.md"}


@pytest.mark.parametrize(("doc", "path", "name"), REFERENCES, ids=lambda value: str(value))
def test_every_named_test_exists(doc: str, path: str, name: str) -> None:
    source = (ROOT / path).read_text(encoding="utf-8")
    assert re.search(rf"^def {name}\(", source, flags=re.MULTILINE), f"{doc} names {path}::{name}, which is gone"


def test_a_built_row_in_the_threat_model_names_a_test() -> None:
    rows = [
        line
        for line in (ROOT / "docs" / "threat-model.md").read_text(encoding="utf-8").splitlines()
        if re.match(r"\| T\d+ \|", line)
    ]
    assert len(rows) == 15
    for row in rows:
        state = row.rstrip("|").split("|")[-1].strip()
        if state.startswith("**Built**"):
            assert REFERENCE.search(row), f"a Built row names no test: {row[:60]}"
        else:
            assert state.startswith(("Partly built", "By design")), f"unexpected state: {state[:40]}"
