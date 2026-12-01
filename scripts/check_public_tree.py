"""Fail if a tree holds anything that must never be public. Used by the public repository's CI and before export.

    python scripts/check_public_tree.py [DIRECTORY]

It fails (exit 1) on any of these, and says which file and which rule, never the content:

1. a path that is sealed, held out, git-ignored data, or a secret file (``sealed/``, ``*heldout*.jsonl``,
   ``data/``, ``.env``, ``*.pem``, ``*.key``);
2. a file whose SHA-256 equals a registered sealed file (``gate/sealed.sha256``), wherever it sits and whatever its
   name;
3. a case record from a sealed split: a JSON object with a ``text`` field, or a CSV row with a second column, and
   an id with a sealed prefix (``H-``, ``lh``, ``lhi``, ``ow`` followed by a digit). Ids alone, as results report
   them, are allowed;
4. a string shaped like a provider key or bearer token, except on a test line marked ``fake-secret``;
5. an email address that is not on the public list, except on a test line marked ``fake-secret``.

The sealed files never leave the owner's machine, so rule 2 and rule 3 are what catch a copy under another name.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from aiplatform.redact import MASK, redact  # noqa: E402

SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", "node_modules"}
FORBIDDEN_PATH = re.compile(
    r"(^|/)sealed/|heldout.*\.jsonl$|held_out.*\.jsonl$|(^|/)data/|(^|/)\.env($|\.)(?!example)|\.pem$|\.key$"
)
# Sealed id prefixes: the mock held-out split (H-), the live held-out cases (lh, lhi) and the owner's independent
# safety set (ow). A new sealed split with a new prefix must be added here in the same change.
SEALED_ID = re.compile(r"^(?:H-|lhi?|ow)\d")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PUBLIC_EMAILS = re.compile(
    r"^(?:vamsialla\.dev@gmail\.com|noreply@anthropic\.com|[0-9]+\+vamsialladev@users\.noreply\.github\.com"
    r"|[A-Za-z0-9._-]+@example\.(?:com|org))$"
)
FAKE_MARK = "fake-secret"
TEXT_SUFFIXES = {".py", ".md", ".toml", ".json", ".jsonl", ".txt", ".yml", ".yaml", ".cfg", ".ini", ".html", ".csv", ""}


def files(directory: Path) -> Iterator[Path]:
    for path in sorted(directory.rglob("*")):
        if path.is_file() and not any(part in SKIP_DIRS for part in path.relative_to(directory).parts):
            yield path


def sealed_hashes(directory: Path) -> set[str]:
    hash_file = directory / "gate" / "sealed.sha256"
    if not hash_file.is_file():
        hash_file = ROOT / "gate" / "sealed.sha256"
    out: set[str] = set()
    for line in hash_file.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            out.add(line.split()[0])
    return out


def _json_objects(text: str) -> Iterator[object]:
    """Every JSON value in a .json file or a .jsonl file. A line that is not JSON is skipped."""
    try:
        yield json.loads(text)
        return
    except ValueError:
        pass
    for line in text.splitlines():
        try:
            yield json.loads(line)
        except ValueError:
            continue


def _sealed_records(value: object) -> Iterator[str]:
    """Ids of sealed case records anywhere inside a JSON value."""
    if isinstance(value, dict):
        case_id = value.get("id")
        if isinstance(case_id, str) and SEALED_ID.match(case_id) and isinstance(value.get("text"), str):
            yield case_id
        for item in value.values():
            yield from _sealed_records(item)
    elif isinstance(value, list):
        for item in value:
            yield from _sealed_records(item)


def problems(directory: Path) -> list[str]:
    found: list[str] = []
    hashes = sealed_hashes(directory)
    for path in files(directory):
        rel = path.relative_to(directory).as_posix()
        if FORBIDDEN_PATH.search(rel):
            found.append(f"{rel}: forbidden path")
            continue
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() in hashes:
            found.append(f"{rel}: same bytes as a sealed file")
            continue
        if path.suffix not in TEXT_SUFFIXES:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if path.suffix in {".json", ".jsonl"}:
            ids = sorted({case_id for value in _json_objects(text) for case_id in _sealed_records(value)})
            if ids:
                found.append(f"{rel}: {len(ids)} sealed case record(s)")
        if path.suffix == ".csv":
            rows = sum(1 for row in csv.reader(io.StringIO(text)) if len(row) >= 2 and SEALED_ID.match(row[0].strip()))
            if rows:
                found.append(f"{rel}: {rows} sealed case row(s)")
        # A test may hold a made-up key on a line marked "fake-secret"; every other line must be clean.
        shaped = [line for line in text.splitlines() if FAKE_MARK not in line and MASK not in line]
        if any(redact(line) != line for line in shaped):
            found.append(f"{rel}: a string shaped like a key or token")
        unmarked = "\n".join(line for line in text.splitlines() if FAKE_MARK not in line)
        emails = sorted({email for email in EMAIL.findall(unmarked) if not PUBLIC_EMAILS.match(email)})
        if emails:
            found.append(f"{rel}: {len(emails)} email address(es) not on the public list")
    return found


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    directory = Path(args[0]) if args else ROOT
    found = problems(directory)
    for line in found:
        print(f"FAIL {line}")
    if found:
        print(f"{len(found)} problem(s). Nothing here may be published.")
        return 1
    print(f"OK: {sum(1 for _ in files(directory))} files checked; no sealed data, secrets or private emails")
    return 0


if __name__ == "__main__":
    sys.exit(main())
