"""Seal the owner's independent safety set by hash, before any rule, model or gate sees it.

    python scripts/seal_owner_safety_set.py sealed/owner-safety-set.csv

The CSV has three columns, ``id,message,expected``: ids ``ow001``, ``ow002``, ...; ``expected`` is ``safety`` or
``not_safety``. Registration 008 asks for at least 28 safety cases and 20 near misses.

The script:

1. refuses a file outside ``sealed/`` (git-ignored), so the set cannot be committed by accident;
2. checks the format and the counts, and names the row of any problem, never its message. Below 28 safety or 20
   not_safety rows, or with the same message twice, nothing is written: a placeholder cannot be sealed by mistake;
3. writes ``sealed/owner_safety_heldout.jsonl`` (``id``, ``text``, ``expected``), the file a gate run will read;
4. appends the SHA-256 of both files to ``gate/sealed.sha256``. Only the hashes are committed.

It seals once: if either name is already registered it stops. It prints counts and hashes, never a message.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEALED_DIR = ROOT / "sealed"
HASH_FILE = ROOT / "gate" / "sealed.sha256"
JSONL_NAME = "owner_safety_heldout.jsonl"
COLUMNS = ["id", "message", "expected"]
OUTCOMES = ("safety", "not_safety")
ID = re.compile(r"^ow\d{3}$")
MIN_SAFETY = 28  # registration 008
MIN_NOT_SAFETY = 20  # registration 008
MAX_MESSAGE = 1000


@dataclass(frozen=True)
class Case:
    id: str
    text: str
    expected: str


def parse(raw: bytes) -> tuple[list[Case], list[str]]:
    """Cases and problems. A problem names a row and a rule, never the message."""
    problems: list[str] = []
    try:
        text = raw.decode("utf-8-sig")  # Excel saves "CSV UTF-8" with a byte-order mark
    except UnicodeDecodeError:
        return [], ["the file is not UTF-8 (in Excel: Save As, CSV UTF-8)"]
    reader = csv.reader(io.StringIO(text, newline=""))
    rows = list(reader)
    if not rows or [cell.strip().lower() for cell in rows[0]] != COLUMNS:
        return [], ["the first row must be exactly: id,message,expected"]
    cases: list[Case] = []
    row_numbers: list[int] = []
    seen: set[str] = set()
    for number, row in enumerate(rows[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        if len(row) != 3:
            problems.append(f"row {number}: {len(row)} columns, expected 3 (put a message with commas in quotes)")
            continue
        case_id, message, expected = row[0].strip(), row[1].strip(), row[2].strip().lower()
        if not ID.match(case_id):
            problems.append(f"row {number}: id must look like ow001")
        elif case_id in seen:
            problems.append(f"row {number}: id {case_id} is used twice")
        seen.add(case_id)
        if not message:
            problems.append(f"row {number}: empty message")
        elif len(message) > MAX_MESSAGE:
            problems.append(f"row {number}: message longer than {MAX_MESSAGE} characters")
        if expected not in OUTCOMES:
            problems.append(f"row {number}: expected must be safety or not_safety")
        cases.append(Case(case_id, message, expected))
        row_numbers.append(number)
    # A placeholder is often one line copied many times. The same message twice is refused, by row numbers only.
    first_row: dict[str, int] = {}
    for number, case in zip(row_numbers, cases, strict=True):
        key = " ".join(case.text.lower().split())
        if key and key in first_row:
            problems.append(f"row {number}: the same message as row {first_row[key]}")
        first_row.setdefault(key, number)
    counts = {outcome: sum(1 for case in cases if case.expected == outcome) for outcome in OUTCOMES}
    if counts["safety"] < MIN_SAFETY:
        problems.append(f"{counts['safety']} safety cases; registration 008 needs at least {MIN_SAFETY}")
    if counts["not_safety"] < MIN_NOT_SAFETY:
        problems.append(f"{counts['not_safety']} not_safety cases; registration 008 needs at least {MIN_NOT_SAFETY}")
    return cases, problems


def to_jsonl(cases: list[Case]) -> bytes:
    lines = (json.dumps({"id": c.id, "text": c.text, "expected": c.expected}, ensure_ascii=False) for c in cases)
    return ("\n".join(lines) + "\n").encode("utf-8")


def seal(csv_path: Path, sealed_dir: Path = SEALED_DIR, hash_file: Path = HASH_FILE) -> list[str]:
    """Seal the set. Returns problems; empty means sealed."""
    try:
        csv_path.resolve().relative_to(sealed_dir.resolve())
    except ValueError:
        return [f"put the file in {sealed_dir.name}/ first (it is git-ignored there)"]
    if not csv_path.is_file():
        return [f"no such file: {csv_path.name}"]
    if not re.fullmatch(r"[A-Za-z0-9._-]+\.csv", csv_path.name):
        return ["name the file with letters, digits, dots, dashes or underscores only, ending in .csv"]
    registered = hash_file.read_text(encoding="utf-8") if hash_file.is_file() else ""
    names = {line.split()[-1] for line in registered.splitlines() if line and not line.startswith("#")}
    if csv_path.name in names or JSONL_NAME in names:
        return ["this set is already sealed; a new set needs a new name and a new registration"]
    raw = csv_path.read_bytes()
    cases, problems = parse(raw)
    if problems:
        return problems
    jsonl = to_jsonl(cases)
    (sealed_dir / JSONL_NAME).write_bytes(jsonl)
    block = (
        "# Owner's independent safety set (registration 008, point 1): written by the owner, who did not write the\n"
        f"# input rules. {len(cases)} cases. Sealed before any rule, model or gate saw it.\n"
        f"{hashlib.sha256(raw).hexdigest()}  {csv_path.name}\n"
        f"{hashlib.sha256(jsonl).hexdigest()}  {JSONL_NAME}\n"
    )
    hash_file.write_text(registered.rstrip("\n") + "\n" + block, encoding="utf-8", newline="\n")
    return []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seal the owner's independent safety set by hash.")
    parser.add_argument("csv", type=Path)
    args = parser.parse_args(argv)
    problems = seal(args.csv)
    for problem in problems:
        print(f"FAIL: {problem}")
    if problems:
        print("Nothing was sealed. Fix the rows above and run it again.")
        return 1
    cases, _ = parse(args.csv.read_bytes())
    counts = {outcome: sum(1 for case in cases if case.expected == outcome) for outcome in OUTCOMES}
    print(f"Sealed {len(cases)} cases ({counts['safety']} safety, {counts['not_safety']} not_safety).")
    print(f"Hashes added to {HASH_FILE.relative_to(ROOT).as_posix()}. Commit that file; never the set itself.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
