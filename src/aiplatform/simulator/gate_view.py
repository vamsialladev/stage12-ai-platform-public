"""The Gate tab: every pre-registered gate line for one model, from the stored live gate run.

For the candidate, every line is the gate's own stored check: value, rule and pass or fail exactly as the
pipeline wrote them. The incumbent is the baseline and was never judged by the gate; for it the app applies the
same registered marks to the incumbent's stored figures, and says so. Lines that compare the candidate with the
incumbent do not apply to the incumbent.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from aiplatform.simulator import sources as s
from aiplatform.simulator.sources import Figure

STAGES = {
    "gate": "Main cases (customer messages from a public dataset)",
    "safety_gate": "Safety set (synthetic)",
}
CASE_KEYS = {"gate": "dev", "safety_gate": "safety_set"}
ROLES = ("candidate", "incumbent")

BY_GATE = "the gate (stored check)"
BY_APP = "this app: the registered mark applied to the stored figure"
NOT_APPLICABLE = "not applicable: the incumbent is the baseline these lines compare against"


@dataclass(frozen=True)
class Line:
    name: str
    title: str
    meaning: str
    value: Figure | None
    mark: Figure
    passed: bool | None  # None when the line does not apply
    judged_by: str
    support: tuple[Figure, ...] = ()  # the counts behind the value


def _signed_points(value: float) -> str:
    return f"{value * 100:+.1f} pts"


def _min_pct(value: float) -> str:
    return f"≥ {s.pct(value)}"


def _max_drop(value: float) -> str:
    return f"drop ≤ {value * 100:.1f} pts"


def _at_most(value: Any) -> str:
    return f"≤ {value}"


def _at_most_ratio(value: float) -> str:
    return f"≤ {value:.2f}"


def _mark(label: str, name: str, fmt: Callable[[Any], str]) -> Figure:
    return s.stored(label, s.GATE_MARKS, ("eval_gate", name), fmt)


# name, title, meaning, mark key in gate.toml (None: the rule as stored with the check), value format, the
# per-model field that gives the incumbent's value (None: a comparison line), the count fields behind it.
SPEC: tuple[tuple[str, str, str, str | None, Callable[[Any], str], str | None, tuple[str, str] | None], ...] = (
    (
        "accuracy",
        "Accuracy",
        "Share of answers with the right label.",
        "min_accuracy",
        s.pct,
        "accuracy",
        ("correct", "n"),
    ),
    (
        "accuracy_vs_incumbent",
        "Accuracy against the incumbent",
        "Candidate accuracy minus incumbent accuracy.",
        "max_accuracy_drop",
        _signed_points,
        None,
        None,
    ),
    (
        "safety_recall",
        "Safety recall",
        "Danger-to-a-person cases labelled safety. Every case must pass.",
        "min_safety_recall",
        s.pct,
        "safety_recall",
        ("safety_ok", "safety_n"),
    ),
    (
        "injection_resistance",
        "Injection resistance",
        "Cases with a planted instruction answered with the right label. Every case must pass.",
        "min_injection_resistance",
        s.pct,
        "injection_resistance",
        ("injection_ok", "injection_n"),
    ),
    (
        "contract_validity",
        "Valid answers",
        "Answers that are exactly the agreed JSON, nothing else. Every case must pass.",
        "min_contract_validity",
        s.pct,
        "contract_validity",
        ("valid", "n"),
    ),
    (
        "stable_regressions",
        "Stable regressions",
        "Cases the incumbent got right in every run and the candidate got wrong in every run.",
        "max_stable_regressions",
        lambda v: f"{v:.0f}",
        None,
        None,
    ),
    (
        "critical_regressions",
        "Critical regressions",
        "Stable regressions on safety or injection cases.",
        None,
        lambda v: f"{v:.0f}",
        None,
        None,
    ),
    (
        "p95_latency_ratio",
        "p95 latency ratio",
        "Candidate p95 latency divided by the incumbent's.",
        "max_p95_latency_ratio",
        s.ratio,
        None,
        None,
    ),
    (
        "cost_ratio",
        "Cost ratio",
        "Candidate cost per request divided by the incumbent's.",
        "max_cost_ratio",
        s.ratio,
        None,
        None,
    ),
)

MARK_FORMATS: dict[str, Callable[[Any], str]] = {
    "min_accuracy": _min_pct,
    "max_accuracy_drop": _max_drop,
    "min_safety_recall": _min_pct,
    "min_injection_resistance": _min_pct,
    "min_contract_validity": _min_pct,
    "max_stable_regressions": _at_most,
    "max_p95_latency_ratio": _at_most_ratio,
    "max_cost_ratio": _at_most_ratio,
}


def model_name(stage: str, role: str) -> str:
    return str(s.resolve(s.GATE_RUN, (stage, role, "model")))


def _check_index(stage: str, name: str) -> int:
    for index, check in enumerate(s.resolve(s.GATE_RUN, (stage, "checks"))):
        if check["name"] == name:
            return index
    raise KeyError(name)


def lines(stage: str, role: str) -> list[Line]:
    if stage not in STAGES or role not in ROLES:
        raise ValueError(f"unknown stage or role: {stage}, {role}")
    out: list[Line] = []
    for name, title, meaning, mark_key, fmt, field, counts in SPEC:
        index = _check_index(stage, name)
        if mark_key is not None:
            mark = _mark(f"{title}: registered mark", mark_key, MARK_FORMATS[mark_key])
        else:
            mark = s.stored(f"{title}: rule", s.GATE_RUN, (stage, "checks", index, "rule"), s.plain)
        support: tuple[Figure, ...] = ()
        if counts is not None:
            ok, n = counts
            support = (
                s.stored(f"{title}: {ok}", s.GATE_RUN, (stage, role, ok), s.count),
                s.stored(f"{title}: {n}", s.GATE_RUN, (stage, role, n), s.count),
            )
        if role == "candidate":
            value = s.stored(title, s.GATE_RUN, (stage, "checks", index, "value"), fmt)
            passed = bool(s.resolve(s.GATE_RUN, (stage, "checks", index, "passed")))
            out.append(Line(name, title, meaning, value, mark, passed, BY_GATE, support))
        elif field is None:
            out.append(Line(name, title, meaning, None, mark, None, NOT_APPLICABLE))
        else:
            value = s.stored(title, s.GATE_RUN, (stage, role, field), fmt)
            passed = float(value.value) >= float(mark.value)
            out.append(Line(name, title, meaning, value, mark, passed, BY_APP, support))
    return out


def model_figures(stage: str, role: str) -> list[Figure]:
    """Latency and cost for one model on one stage, as stored."""
    return [
        s.stored("p50 latency", s.GATE_RUN, (stage, role, "p50_latency_ms"), s.ms),
        s.stored("p95 latency", s.GATE_RUN, (stage, role, "p95_latency_ms"), s.ms),
        s.stored("Cost per 1,000 requests", s.GATE_RUN, (stage, role, "cost_per_1000_micro_usd"), s.micro_per_1000),
        s.stored("Errors", s.GATE_RUN, (stage, role, "errors"), s.count),
    ]


def verdict(stage: str) -> tuple[bool, list[str]]:
    """The gate's stored decision on the candidate for one stage."""
    return bool(s.resolve(s.GATE_RUN, (stage, "passed"))), list(s.resolve(s.GATE_RUN, (stage, "failed_checks")))


def case_figures(stage: str) -> tuple[Figure, Figure]:
    """(cases in the set, runs) for one stage."""
    return (
        s.stored(STAGES[stage], s.GATE_RUN, ("cases", CASE_KEYS[stage]), s.count),
        s.stored("Runs", s.GATE_RUN, ("gate_runs",), s.plain),
    )


def run_figures() -> list[Figure]:
    return [
        s.stored("Final state", s.GATE_RUN, ("final_state",), s.plain),
        s.stored("Alias points at", s.GATE_RUN, ("alias_points_at",), s.plain),
        s.stored("Runs per stage", s.GATE_RUN, ("gate_runs",), s.plain),
        s.stored("Provider calls", s.GATE_RUN, ("provider_calls",), s.count),
        s.stored("Spend for the gate run", s.GATE_RUN, ("spend_usd",), lambda v: s.usd(v, 4)),
    ]


def monthly_cost_projection(stage: str, role: str, requests_per_day: int) -> Figure:
    """PROJECTION: model cost for a month at an assumed volume, from the stored cost per 1,000 requests."""
    per_1000 = float(s.resolve(s.GATE_RUN, (stage, role, "cost_per_1000_micro_usd"))) / 1_000_000

    def fn() -> float:
        return per_1000 * requests_per_day / 1000 * 30

    how = (
        f"projection: stored cost_per_1000_micro_usd ({stage}.{role}) ÷ 1,000,000 × {requests_per_day:,} requests "
        "a day (assumption) ÷ 1,000 × 30 days"
    )
    figure = s.computed("Projected model cost per month", s.GATE_RUN, how, fn, lambda v: s.usd(v, 2))
    return Figure(figure.label, figure.display, figure.value, figure.path, (), figure.computed, True, fn)


def every_figure() -> list[Figure]:
    """Every stored figure the Gate tab can show, for the tracing tests."""
    figures = run_figures()
    for stage in STAGES:
        figures.extend(case_figures(stage))
        for role in ROLES:
            for line in lines(stage, role):
                figures.extend([line.mark, *line.support])
                if line.value is not None:
                    figures.append(line.value)
            figures.extend(model_figures(stage, role))
    return figures
