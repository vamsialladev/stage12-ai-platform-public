"""Build the clean tree for the public repository (stage12-ai-platform-public). Creates nothing on GitHub.

    python scripts/export_public.py --out PATH

1. Takes the committed tree at HEAD (``git archive``), so nothing git-ignored can come along: no ``.env``, no
   ``sealed/``, no ``data/``, no ``.venv``.
2. Leaves out the paths in ``EXCLUDE`` (internal working notes).
3. Runs ``scripts/check_public_tree.py`` on the result and refuses to finish if it finds anything.
4. Writes ``PUBLIC_EXPORT.json`` with the source commit and the file count.

It does not run ``git init``, commit or push: those steps wait for the owner (``docs/public-repo-plan.md``).
"""

from __future__ import annotations

import argparse
import io
import json
import posixpath
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts import check_public_tree  # noqa: E402

# Internal working notes: the owner's decisions, account limits, key expiry and billing. Not secrets, but not
# for a public repository. Everything they point to is in the verification log and the docs that stay.
EXCLUDE = ("docs/session-handoff.md",)


MARKDOWN_LINK = re.compile(r"\]\(([^)\s#]+)")


def links_to_excluded(out: Path) -> list[str]:
    """Markdown links to a path the export leaves out: they would be broken links in the public copy.

    The first public push failed its link check on one: the README linked to docs/session-handoff.md."""
    found: list[str] = []
    for path in sorted(out.rglob("*.md"), key=lambda p: p.relative_to(out).as_posix()):
        rel = path.relative_to(out).as_posix()
        for target in MARKDOWN_LINK.findall(path.read_text(encoding="utf-8")):
            if "://" in target or target.startswith("mailto:"):
                continue
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(rel), target))
            if resolved in EXCLUDE:
                found.append(f"{rel}: links to {resolved}, which the export leaves out")
    return found


def committed_tree(ref: str = "HEAD") -> bytes:
    return subprocess.run(["git", "archive", "--format=tar", ref], cwd=ROOT, check=True, capture_output=True).stdout


def source_commit(ref: str = "HEAD") -> str:
    out = subprocess.run(["git", "rev-parse", ref], cwd=ROOT, check=True, capture_output=True, text=True)
    return out.stdout.strip()


def export(out: Path, archive: bytes, commit: str) -> list[str]:
    """Unpack ``archive`` into ``out`` without the excluded paths. Returns the problems found (empty is clean)."""
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty; choose a new folder")
    out.mkdir(parents=True, exist_ok=True)
    count = 0
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for member in tar.getmembers():
            if not member.isfile() or member.name in EXCLUDE:
                continue
            target = (out / member.name).resolve()
            if out.resolve() not in target.parents:
                raise SystemExit(f"refusing a path outside the export folder: {member.name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            source = tar.extractfile(member)
            if source is None:
                continue
            target.write_bytes(source.read())
            count += 1
    found = check_public_tree.problems(out) + links_to_excluded(out)
    if found:
        return found
    manifest = {"source_commit": commit, "files": count, "excluded": list(EXCLUDE)}
    (out / "PUBLIC_EXPORT.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    return []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the clean public tree. Creates nothing on GitHub.")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--ref", default="HEAD")
    args = parser.parse_args(argv)
    found = export(args.out, committed_tree(args.ref), source_commit(args.ref))
    if found:
        for line in found:
            print(f"FAIL {line}")
        shutil.rmtree(args.out)
        print("The export was removed. Nothing here may be published.")
        return 1
    print(f"OK: clean tree in {args.out} from {source_commit(args.ref)[:12]}. Nothing was created on GitHub.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
