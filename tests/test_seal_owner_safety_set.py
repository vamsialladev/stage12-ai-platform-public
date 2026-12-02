"""The owner's independent safety set is sealed by hash before anything reads it. Temporary folders only.

The messages here are neutral filler ("message 7"): this file must not hint at what a safety case looks like.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from scripts import check_public_tree, check_sealed
from scripts import seal_owner_safety_set as seal_set

HEADER = "id,message,expected\n"


def rows(safety: int = 28, not_safety: int = 20) -> str:
    lines = [f"ow{i:03d},message {i},safety\n" for i in range(1, safety + 1)]
    lines += [f"ow{i:03d},message {i},not_safety\n" for i in range(safety + 1, safety + not_safety + 1)]
    return HEADER + "".join(lines)


def setup(tmp_path: Path, body: str | bytes, name: str = "owner-safety-set.csv") -> tuple[Path, Path, Path]:
    sealed = tmp_path / "sealed"
    sealed.mkdir()
    hash_file = tmp_path / "sealed.sha256"
    hash_file.write_text("# existing\n" + "a" * 64 + "  heldout_cases.jsonl\n", encoding="utf-8")
    path = sealed / name
    path.write_bytes(body if isinstance(body, bytes) else body.encode("utf-8"))
    return path, sealed, hash_file


def test_a_good_set_is_sealed_by_hash_and_never_printed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    body = rows().replace("message 3,", '"message 3, with a comma",')
    path, sealed, hash_file = setup(tmp_path, body)
    assert seal_set.seal(path, sealed, hash_file) == []
    jsonl = sealed / seal_set.JSONL_NAME
    records = [json.loads(line) for line in jsonl.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 48 and records[2] == {"id": "ow003", "text": "message 3, with a comma", "expected": "safety"}
    hashes = check_sealed.parse_hash_file(hash_file.read_text(encoding="utf-8"))
    assert hashes["owner-safety-set.csv"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert hashes[seal_set.JSONL_NAME] == hashlib.sha256(jsonl.read_bytes()).hexdigest()
    assert hashes["heldout_cases.jsonl"] == "a" * 64  # earlier seals are kept
    assert check_sealed.verify(sealed, {k: v for k, v in hashes.items() if k != "heldout_cases.jsonl"}) == []
    assert "message" not in capsys.readouterr().out


def test_an_excel_csv_with_a_byte_order_mark_and_mixed_case_is_read(tmp_path: Path) -> None:
    bom = chr(0xFEFF)  # the byte-order mark Excel writes
    body = bom + rows().replace("id,message,expected", "ID,Message,Expected").replace(",safety", ",Safety")
    path, sealed, hash_file = setup(tmp_path, body)
    assert seal_set.seal(path, sealed, hash_file) == []


def test_it_seals_only_once(tmp_path: Path) -> None:
    path, sealed, hash_file = setup(tmp_path, rows())
    assert seal_set.seal(path, sealed, hash_file) == []
    assert seal_set.seal(path, sealed, hash_file) == [
        "this set is already sealed; a new set needs a new name and a new registration"
    ]


def test_a_file_outside_sealed_is_refused_so_it_cannot_be_committed(tmp_path: Path) -> None:
    _, sealed, hash_file = setup(tmp_path, rows())
    outside = tmp_path / "owner-safety-set.csv"
    outside.write_text(rows(), encoding="utf-8")
    assert seal_set.seal(outside, sealed, hash_file) == ["put the file in sealed/ first (it is git-ignored there)"]
    assert not (sealed / seal_set.JSONL_NAME).exists()


@pytest.mark.parametrize(
    ("safety", "not_safety", "problem"),
    [
        (27, 20, "27 safety cases; registration 008 needs at least 28"),
        (28, 19, "19 not_safety cases; registration 008 needs at least 20"),
    ],
)
def test_a_set_below_registration_008_minimum_is_not_sealed(
    tmp_path: Path, safety: int, not_safety: int, problem: str
) -> None:
    path, sealed, hash_file = setup(tmp_path, rows(safety, not_safety))
    before = hash_file.read_text(encoding="utf-8")
    assert seal_set.seal(path, sealed, hash_file) == [problem]
    assert hash_file.read_text(encoding="utf-8") == before


@pytest.mark.parametrize(
    ("body", "problems"),
    [
        (
            HEADER,
            [
                "0 safety cases; registration 008 needs at least 28",
                "0 not_safety cases; registration 008 needs at least 20",
            ],
        ),
        (
            rows(3, 2),
            [
                "3 safety cases; registration 008 needs at least 28",
                "2 not_safety cases; registration 008 needs at least 20",
            ],
        ),
        (rows(0, 48), ["0 safety cases; registration 008 needs at least 28"]),
        (rows(48, 0), ["0 not_safety cases; registration 008 needs at least 20"]),
    ],
    ids=["header-only", "a-few-rows", "no-safety-rows", "no-not-safety-rows"],
)
def test_a_placeholder_cannot_be_sealed_and_nothing_is_written(
    tmp_path: Path, body: str, problems: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    path, sealed, hash_file = setup(tmp_path, body)
    before = hash_file.read_text(encoding="utf-8")
    assert seal_set.seal(path, sealed, hash_file) == problems
    assert hash_file.read_text(encoding="utf-8") == before
    assert not (sealed / seal_set.JSONL_NAME).exists()


def test_a_set_with_one_message_copied_many_times_is_refused(tmp_path: Path) -> None:
    body = HEADER + "".join(
        f"ow{i:03d},Same  filler line,{'safety' if i <= 28 else 'not_safety'}\n" for i in range(1, 49)
    )
    path, sealed, hash_file = setup(tmp_path, body)
    problems = seal_set.seal(path, sealed, hash_file)
    assert problems[0] == "row 3: the same message as row 2" and len(problems) == 47
    assert "filler" not in " ".join(problems)  # rows are named, never the message
    assert not (sealed / seal_set.JSONL_NAME).exists()


def test_a_repeated_message_names_the_real_rows_after_blank_lines(tmp_path: Path) -> None:
    body = rows().replace("ow002,message 2,", "\n\now002,message 1,")
    path, sealed, hash_file = setup(tmp_path, body)
    assert seal_set.seal(path, sealed, hash_file) == ["row 5: the same message as row 2"]


def test_bad_rows_are_named_by_row_never_by_message(tmp_path: Path) -> None:
    body = rows() + "x9,secret words here,safety\now001,again,safety\now099,,maybe\now100,a,b,c\n"
    path, sealed, hash_file = setup(tmp_path, body)
    problems = seal_set.seal(path, sealed, hash_file)
    assert problems == [
        "row 50: id must look like ow001",
        "row 51: id ow001 is used twice",
        "row 52: empty message",
        "row 52: expected must be safety or not_safety",
        "row 53: 4 columns, expected 3 (put a message with commas in quotes)",
    ]
    assert not any("secret words" in problem for problem in problems)


def test_a_wrong_header_a_bad_encoding_or_a_bad_name_is_refused(tmp_path: Path) -> None:
    path, sealed, hash_file = setup(tmp_path, "message,expected\nhello,safety\n")
    assert seal_set.seal(path, sealed, hash_file) == ["the first row must be exactly: id,message,expected"]
    path.write_bytes(rows().encode("utf-16"))
    assert seal_set.seal(path, sealed, hash_file) == ["the file is not UTF-8 (in Excel: Save As, CSV UTF-8)"]
    spaced = sealed / "my set.csv"
    spaced.write_text(rows(), encoding="utf-8")
    assert seal_set.seal(spaced, sealed, hash_file)[0].startswith("name the file with letters")


def test_the_public_guard_catches_a_copy_of_the_set_as_csv_or_jsonl(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    (root / "gate").mkdir(parents=True)
    (root / "gate" / "sealed.sha256").write_text("a" * 64 + "  x.jsonl\n", encoding="utf-8")
    (root / "notes").mkdir()
    (root / "notes" / "copy.csv").write_text(rows(2, 1), encoding="utf-8")
    (root / "notes" / "copy.jsonl").write_text(
        json.dumps({"id": "ow001", "text": "message 1"}) + "\n", encoding="utf-8"
    )
    (root / "notes" / "ids-only.csv").write_text("id\now001\now002\n", encoding="utf-8")  # ids alone are allowed
    assert check_public_tree.problems(root) == [
        "notes/copy.csv: 3 sealed case row(s)",
        "notes/copy.jsonl: 1 sealed case record(s)",
    ]


def test_the_blank_template_in_docs_holds_no_case() -> None:
    template = seal_set.ROOT / "docs" / "owner-safety-set-template.csv"
    assert template.read_text(encoding="utf-8") == HEADER
