"""Where every displayed number comes from.

A ``Figure`` is a number as shown, plus the committed file and the key path (or the computation over records) it
comes from. ``resolve`` reads that path back from the file; the tests check that every figure the app can show
resolves to exactly the value it displays. The public repository holds the same files at the same paths.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
PUBLIC_REPO = "https://github.com/vamsialladev/stage12-ai-platform-public"

GATE_RUN = "results/live/run-20261129T233332Z.json"
GATE_REPORT = "results/live/run-20261129T233332Z.md"
MECHANICS_RUN = "results/live/mechanics-20261130T035609Z.json"
MECHANICS_REPORT = "results/live/mechanics-20261130T035609Z.md"
MECHANICS_RECORDS = "results/live/mechanics-20261130T035609Z-answers.jsonl"
GATE_MARKS = "gate/gate.toml"
GUARDRAILS_CONFIG = "config/guardrails.toml"
RULES_CODE = "src/aiplatform/safety_rules.py"
RULES_RESULT = "results/guardrails/rules-dev-after-wildlife-fix-2026-12-01.json"

Key = tuple[str | int, ...]


def public_url(path: str) -> str:
    return f"{PUBLIC_REPO}/blob/main/{path}"


@cache
def load(path: str) -> Any:
    """A committed JSON or TOML file, parsed once."""
    text = (ROOT / path).read_text(encoding="utf-8")
    if path.endswith(".toml"):
        return tomllib.loads(text)
    return json.loads(text)


@cache
def records(path: str = MECHANICS_RECORDS) -> tuple[dict[str, Any], ...]:
    """Every stored call of the mechanics run, in the order it was made (field ``n``)."""
    lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines if line.strip()]
    return tuple(sorted(rows, key=lambda row: int(row["n"])))


def resolve(path: str, key: Key) -> Any:
    value: Any = load(path)
    for part in key:
        value = value[part]
    return value


def key_text(key: Key) -> str:
    out = ""
    for part in key:
        out += f"[{part}]" if isinstance(part, int) else (f".{part}" if out else str(part))
    return out


@dataclass(frozen=True)
class Figure:
    """One number as the app shows it, and where it comes from.

    ``key`` points into a JSON or TOML file. A figure computed over records has ``key`` empty and ``computed`` set:
    a plain description of the computation, and ``recompute`` gives the raw value again from the file.
    """

    label: str
    display: str
    value: Any
    path: str
    key: Key = ()
    computed: str = ""
    projection: bool = False
    recompute: Callable[[], Any] | None = field(default=None, compare=False, repr=False)

    def citation(self) -> str:
        where = key_text(self.key) if self.key else self.computed
        return f"{self.path} → {where}"

    def actual(self) -> Any:
        """The value read back from the file (or recomputed from its records)."""
        if self.key:
            return resolve(self.path, self.key)
        if self.recompute is None:
            raise ValueError(f"{self.label}: no key and no computation")
        return self.recompute()


def stored(label: str, path: str, key: Key, fmt: Callable[[Any], str]) -> Figure:
    value = resolve(path, key)
    return Figure(label, fmt(value), value, path, key)


def computed(label: str, path: str, how: str, fn: Callable[[], Any], fmt: Callable[[Any], str]) -> Figure:
    value = fn()
    return Figure(label, fmt(value), value, path, (), how, recompute=fn)


# --- formats -----------------------------------------------------------------------------------------------------


def pct(value: float, digits: int = 1) -> str:
    return f"{value * 100:.{digits}f}%"


def ms(value: float) -> str:
    return f"{value:,.0f} ms"


def ratio(value: float) -> str:
    return f"{value:.2f}"


def count(value: int) -> str:
    return f"{value:,}"


def usd(value: float, digits: int = 4) -> str:
    return f"${value:,.{digits}f}"


def micro_per_1000(value: float) -> str:
    """Stored as micro-dollars per 1,000 requests; shown in dollars."""
    return f"${value / 1_000_000:.3f}"


def plain(value: Any) -> str:
    return str(value)


def all_displays(figures: Sequence[Figure]) -> set[str]:
    return {figure.display for figure in figures}
