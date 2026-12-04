"""Keep the running simulator's code consistent after an in-place update (how Streamlit Community Cloud deploys).

Found on the live app on 2026-12-04: after a push, Streamlit re-ran the new page script but kept the old
``aiplatform`` modules in memory, so the page read ``gd.PRESETS`` from an old ``guardrail_demo`` that did not have
it, and the Guardrails tab failed with an AttributeError. The same fault and fix as the hotel-ops-assistant's
``codeguard.py`` (its decision 47).

Before importing anything from ``src/aiplatform``, the page compares a fingerprint of those files with the one this
process last saw. If it changed, or on the first check when ``aiplatform`` modules are already loaded (a process that
started before this guard existed), it drops them so they are all imported fresh, together. In a fresh process
nothing is loaded yet, so nothing is dropped. Standalone on purpose: it never imports from ``aiplatform``.
"""

from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import MutableMapping
from pathlib import Path

PACKAGE = "aiplatform"
STAMP_KEY = "AIP_SIMULATOR_CODE_STAMP"


def code_stamp(src: Path) -> str:
    """Changes whenever a .py file under ``src/aiplatform`` is added, removed or edited."""
    parts = []
    for path in sorted((Path(src) / PACKAGE).rglob("*.py")):
        stat = path.stat()
        parts.append(f"{path.relative_to(src).as_posix()}:{stat.st_mtime_ns}:{stat.st_size}")
    return hashlib.sha1("|".join(parts).encode(), usedforsecurity=False).hexdigest()


def package_modules(names: list[str]) -> list[str]:
    return [name for name in names if name == PACKAGE or name.startswith(f"{PACKAGE}.")]


def refresh(
    src: Path,
    environ: MutableMapping[str, str] = os.environ,
    modules: MutableMapping[str, object] = sys.modules,  # type: ignore[assignment]
) -> list[str]:
    """Drop the ``aiplatform`` modules when their files changed since this process last checked. Returns the names."""
    stamp = code_stamp(src)
    previous = environ.get(STAMP_KEY)
    environ[STAMP_KEY] = stamp
    if previous == stamp:
        return []
    dropped = package_modules(list(modules))
    for name in dropped:
        modules.pop(name, None)
    return dropped
