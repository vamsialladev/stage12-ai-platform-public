"""List the models that retire soon, and the aliases that still point at them (ADR 0009).

A model change takes time (eval gate, shadow, canary), so it has to start well before the retirement date.
The date is an argument, so the report is repeatable:

    python scripts/deprecation_report.py --today 2026-11-28 --days 180

Exit code 1 when an alias points at a model that retires inside the window, 0 otherwise.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from aiplatform.registry import ModelRegistry, load_registry  # noqa: E402

DEFAULT_REGISTRY = ROOT / "config" / "models.toml"


def report_lines(registry: ModelRegistry, today: date, days: int) -> tuple[list[str], bool]:
    """The report, and whether any alias is at risk."""
    lines = [f"Models retiring within {days} days of {today.isoformat()}:"]
    at_risk = False
    found = registry.retiring_within(today, days)
    if not found:
        lines.append("  none")
    for spec, aliases in found:
        left = (spec.retirement_date - today).days if spec.retirement_date else 0
        pointer = f"aliases: {', '.join(aliases)}" if aliases else "no alias points at it"
        lines.append(f"  {spec.id} ({spec.provider}) retires {spec.retirement_date} in {left} days; {pointer}")
        at_risk = at_risk or bool(aliases)
    if at_risk:
        lines.append("ACTION: start a model change for each alias above (docs/runbooks/bad-model-rollout.md).")
    lines += watch_lines(registry, today, days)
    return lines, at_risk


def watch_lines(registry: ModelRegistry, today: date, days: int) -> list[str]:
    """Models with a provider note "retirement not sooner than <date>" and no retirement date yet.

    The note is a floor, so nothing is at risk by a known date and the exit code does not change. Once the floor
    is inside the window (or behind us) a retirement can be announced at any time: a person should check.
    """
    lines: list[str] = []
    for spec in registry.models():
        floor = spec.retirement_not_before
        if floor is None or spec.retirement_date is not None or (floor - today).days > days:
            continue
        aliases = registry.aliases_for(spec.id)
        pointer = f"aliases: {', '.join(aliases)}" if aliases else "no alias points at it"
        when = "passed" if floor <= today else f"in {(floor - today).days} days"
        lines.append(
            f"WATCH: {spec.id} ({spec.provider}) retirement not sooner than {floor} ({when}), "
            f"no retirement date announced; {pointer}"
        )
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Models that retire soon, and the aliases that point at them.")
    parser.add_argument("--today", type=date.fromisoformat, default=datetime.now(tz=UTC).date())
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    args = parser.parse_args(argv)
    lines, at_risk = report_lines(load_registry(args.registry), args.today, args.days)
    print("\n".join(lines))
    return 1 if at_risk else 0


if __name__ == "__main__":
    sys.exit(main())
