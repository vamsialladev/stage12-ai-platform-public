"""Guard for the sealed held-out split.

The held-out cases of the model-change gate never enter the git tree. Only their SHA-256 is committed, in
``gate/sealed.sha256``. This script fails when:

* any tracked file sits under ``sealed/`` or looks like a held-out file, or
* ``gate/sealed.sha256`` exists but is not one valid hash line per file, or
* a registered gate file (``gate/gate.toml``, ``gate/dev_cases.jsonl``) no longer matches ``gate/pins.sha256``.

With ``--verify PATH`` it also hashes the real files (owner's machine only) and compares them.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HASH_FILE = ROOT / "gate" / "sealed.sha256"
PIN_FILE = ROOT / "gate" / "pins.sha256"
LINE = re.compile(r"^(?P<sha>[0-9a-f]{64})  (?P<name>[A-Za-z0-9._/-]+)$")
FORBIDDEN = re.compile(r"(^|/)sealed/|heldout.*\.jsonl$|held_out.*\.jsonl$")


def tracked_files() -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, check=True, capture_output=True, text=True)
    return [line for line in out.stdout.splitlines() if line]


def forbidden_paths(paths: list[str]) -> list[str]:
    return [p for p in paths if FORBIDDEN.search(p)]


def parse_hash_file(text: str) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line or line.startswith("#"):
            continue
        match = LINE.match(line)
        if match is None:
            raise ValueError(f"bad line in sealed.sha256: {line!r}")
        hashes[match["name"]] = match["sha"]
    return hashes


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(directory: Path, hashes: dict[str, str]) -> list[str]:
    problems: list[str] = []
    for name, expected in hashes.items():
        target = directory / name
        if not target.is_file():
            problems.append(f"missing sealed file: {name}")
        elif sha256_of(target) != expected:
            problems.append(f"hash mismatch: {name}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", type=Path, help="directory holding the sealed files (never in CI)")
    args = parser.parse_args(argv)

    problems = [f"sealed file is tracked by git: {p}" for p in forbidden_paths(tracked_files())]
    hashes: dict[str, str] = {}
    if HASH_FILE.exists():
        try:
            hashes = parse_hash_file(HASH_FILE.read_text(encoding="utf-8"))
        except ValueError as exc:
            problems.append(str(exc))
    if args.verify is not None:
        problems.extend(verify(args.verify, hashes))

    pins: dict[str, str] = {}
    if PIN_FILE.exists():
        try:
            pins = parse_hash_file(PIN_FILE.read_text(encoding="utf-8"))
        except ValueError as exc:
            problems.append(str(exc))
        problems.extend(f"registered gate file: {p}" for p in verify(PIN_FILE.parent, pins))

    for problem in problems:
        print(f"FAIL: {problem}")
    if problems:
        return 1
    print(f"OK: no sealed file in the tree; {len(hashes)} sealed hash(es); {len(pins)} gate pin(s) match")
    return 0


if __name__ == "__main__":
    sys.exit(main())
