"""The Rollout tab: replay the stored mechanics run (registration 006) step by step, from its stored calls.

Every counter is recomputed from ``results/live/mechanics-...-answers.jsonl``, the record of every call the run
made, in order. The rollback frame shows the pipeline's own stored numbers next to the recomputed ones; the tests
check that they agree. A mechanics test, not a promotion decision: the live gate had already rejected the
candidate.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from aiplatform.pipeline.evals import percentile
from aiplatform.pipeline.triage import parse_label
from aiplatform.simulator import sources as s
from aiplatform.simulator.sources import Figure

ROLLOUTS = {
    "rollout_a": ("A", "Rollout A: real traffic, no planted failure"),
    "rollout_b": ("B", "Rollout B: a planted failure on the candidate"),
}
SERVICE_LABELS = ("restaurant", "hotel", "attraction", "train", "taxi")
SHADOW_MARKS = (50, 100, 150)


@dataclass(frozen=True)
class Frame:
    phase: str  # start, shadow, shadow_done, canary, rollback, after
    title: str
    text: str
    figures: tuple[Figure, ...]
    serving: str  # which model answers the guests at this point


def _part(rollout: str, name: str) -> list[dict[str, Any]]:
    letter = ROLLOUTS[rollout][0]
    return [row for row in s.records() if row["part"] == f"{letter}:{name}"]


def _models(rollout: str) -> tuple[str, str]:
    return str(s.resolve(s.MECHANICS_RUN, ("incumbent",))), str(s.resolve(s.MECHANICS_RUN, ("candidate",)))


def shadow_pairs(rollout: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """(incumbent answer the guest got, candidate's mirrored answer), in order."""
    rows = _part(rollout, "shadow")
    tenant = [row for row in rows if row["kind"] == "tenant"]
    mirror = [row for row in rows if row["kind"] == "shadow"]
    pairs = list(zip(tenant, mirror, strict=True))
    for incumbent, candidate in pairs:
        if incumbent["case"] != candidate["case"]:
            raise ValueError("shadow records out of step")
    return pairs


def shadow_counts(rollout: str, upto: int) -> tuple[int, int, int]:
    """(requests, agreeing answers, candidate errors) after the first ``upto`` mirrored requests."""
    agree = errors = 0
    pairs = shadow_pairs(rollout)[:upto]
    for incumbent, candidate in pairs:
        if candidate["error"] is not None:
            errors += 1
            continue
        label = parse_label(candidate["answer"], SERVICE_LABELS)
        if label is not None and label == parse_label(incumbent["answer"], SERVICE_LABELS):
            agree += 1
    return len(pairs), agree, errors


@dataclass(frozen=True)
class Arms:
    canary_requests: int
    candidate_requests: int
    candidate_errors: int
    incumbent_errors: int
    incumbent_requests: int
    candidate_p95: float
    incumbent_p95: float

    @property
    def candidate_error_rate(self) -> float:
        return self.candidate_errors / self.candidate_requests if self.candidate_requests else 0.0

    @property
    def incumbent_error_rate(self) -> float:
        return self.incumbent_errors / self.incumbent_requests if self.incumbent_requests else 0.0


def canary_arms(rollout: str, candidate_seen: int) -> Arms:
    """The two arms of the canary up to and including the candidate's ``candidate_seen``-th request.

    Same rules as the pipeline (``Rollout.on_served``): an error counts against the error rate and has no latency.
    """
    _, candidate_model = _models(rollout)
    seen = 0
    taken: list[dict[str, Any]] = []
    for row in _part(rollout, "canary"):
        taken.append(row)
        if row["model"] == candidate_model:
            seen += 1
            if seen == candidate_seen:
                break
    cand = [row for row in taken if row["model"] == candidate_model]
    inc = [row for row in taken if row["model"] != candidate_model]

    def ok(rows: list[dict[str, Any]]) -> list[float]:
        return [float(row["latency_ms"]) for row in rows if row["error"] is None]

    return Arms(
        canary_requests=len(taken),
        candidate_requests=len(cand),
        candidate_errors=sum(row["error"] is not None for row in cand),
        incumbent_errors=sum(row["error"] is not None for row in inc),
        incumbent_requests=len(inc),
        candidate_p95=percentile(ok(cand), 95),
        incumbent_p95=percentile(ok(inc), 95),
    )


def check_due(candidate_seen: int) -> bool:
    """The pipeline checks the step at the 20th candidate request and every 20 after (gate/gate.toml)."""
    canary = s.resolve(s.GATE_MARKS, ("canary",))
    first, every = int(canary["min_requests_before_check"]), int(canary["check_every"])
    return candidate_seen >= first and (candidate_seen - first) % every == 0


def breach(arms: Arms) -> str | None:
    """The first rollback trigger the arms breach, in the pipeline's order (error rate, then latency)."""
    canary = s.resolve(s.GATE_MARKS, ("canary",))
    if arms.candidate_error_rate - arms.incumbent_error_rate > float(canary["max_error_rate_increase"]):
        return "error_rate"
    if arms.incumbent_p95 and arms.candidate_p95 > float(canary["max_p95_latency_ratio"]) * arms.incumbent_p95:
        return "latency"
    return None


def after_rollback(rollout: str) -> tuple[int, int]:
    """(requests sent after the rollback, of them answered by the candidate)."""
    _, candidate_model = _models(rollout)
    rows = _part(rollout, "after_rollback")
    return len(rows), sum(row["model"] == candidate_model for row in rows)


# --- frames --------------------------------------------------------------------------------------------------


def _computed(label: str, how: str, fn: Callable[[], Any], fmt: Callable[[Any], str]) -> Figure:
    return s.computed(label, s.MECHANICS_RECORDS, how, fn, fmt)


def _shadow(rollout: str, upto: int, index: int) -> Callable[[], int]:
    def fn() -> int:
        return shadow_counts(rollout, upto)[index]

    return fn


def _arm(rollout: str, seen: int, attribute: str) -> Callable[[], Any]:
    def fn() -> Any:
        return getattr(canary_arms(rollout, seen), attribute)

    return fn


def _pct0(value: float) -> str:
    return s.pct(value, 0)


def _rollback_detail(rollout: str) -> dict[str, Any]:
    for entry in s.resolve(s.MECHANICS_RUN, (rollout, "audit")):
        if entry["action"] == "rollback":
            return dict(entry["detail"])
    raise ValueError(f"{rollout}: no rollback in the audit")


def _audit_index(rollout: str, action: str) -> int:
    for index, entry in enumerate(s.resolve(s.MECHANICS_RUN, (rollout, "audit"))):
        if entry["action"] == action:
            return index
    raise KeyError(action)


def frames(rollout: str) -> list[Frame]:
    if rollout not in ROLLOUTS:
        raise ValueError(f"unknown rollout: {rollout}")
    letter = ROLLOUTS[rollout][0]
    incumbent, candidate = _models(rollout)
    out: list[Frame] = [
        Frame(
            "start",
            "Proposed, in mechanics mode",
            "The candidate is proposed. A mechanics test skips the gate through one audited step and can never "
            "promote. Guests are answered by the incumbent.",
            (
                s.stored("Label on the run", s.MECHANICS_RUN, (rollout, "label"), s.plain),
                s.stored("Planted failure", s.MECHANICS_RUN, (rollout, "planted_failure"), s.plain),
            ),
            incumbent,
        )
    ]
    total = len(shadow_pairs(rollout))
    for upto in (*SHADOW_MARKS, total):
        how = (
            f"records with part '{letter}:shadow', first {upto} pairs: candidate label equals incumbent label "
            "(parse_label), errors excluded"
        )
        out.append(
            Frame(
                "shadow",
                f"Shadow: {upto} of {total} requests mirrored",
                "Every guest request is answered by the incumbent and copied to the candidate. The candidate's "
                "answer is compared and thrown away; no guest sees it.",
                (
                    _computed("Mirrored requests", how, _shadow(rollout, upto, 0), s.count),
                    _computed("Same label as the incumbent", how, _shadow(rollout, upto, 1), s.count),
                    _computed("Candidate errors", how, _shadow(rollout, upto, 2), s.count),
                ),
                incumbent,
            )
        )
    finish = _audit_index(rollout, "finish_shadow")
    out.append(
        Frame(
            "shadow_done",
            "Shadow passed its registered marks",
            "The pipeline checks the shadow against the marks registered before any code existed.",
            (
                s.stored("Agreement (stored)", s.MECHANICS_RUN, (rollout, "shadow", "agreement"), s.pct),
                s.stored("Minimum agreement", s.GATE_MARKS, ("shadow", "min_agreement"), s.pct),
                s.stored("Requests (stored)", s.MECHANICS_RUN, (rollout, "shadow", "requests"), s.count),
                s.stored("Minimum requests", s.GATE_MARKS, ("shadow", "min_requests"), s.count),
                s.stored("Shadow passed", s.MECHANICS_RUN, (rollout, "shadow", "passed"), s.plain),
                s.stored("Audit step", s.MECHANICS_RUN, (rollout, "audit", finish, "to"), s.plain),
            ),
            incumbent,
        )
    )
    detail = _rollback_detail(rollout)
    limit = int(detail["candidate_requests"])
    share = canary_share()
    first = s.stored("First check at candidate request", s.GATE_MARKS, ("canary", "min_requests_before_check"), s.count)
    max_ratio = s.stored("Maximum p95 ratio", s.GATE_MARKS, ("canary", "max_p95_latency_ratio"), s.ratio)
    max_rise = s.stored(
        "Maximum error-rate rise", s.GATE_MARKS, ("canary", "max_error_rate_increase"), lambda v: s.pct(v, 0)
    )
    for seen in range(1, limit + 1):
        how = (
            f"records with part '{letter}:canary' up to the candidate's request {seen}: nearest-rank p95 of "
            "latency_ms over answers without an error; error rate = calls with an error ÷ calls"
        )
        figures = (
            _computed("Canary requests so far", how, _arm(rollout, seen, "canary_requests"), s.count),
            _computed("Answered by the candidate", how, _arm(rollout, seen, "candidate_requests"), s.count),
            _computed("Candidate p95", how, _arm(rollout, seen, "candidate_p95"), s.ms),
            _computed("Incumbent p95", how, _arm(rollout, seen, "incumbent_p95"), s.ms),
            _computed("Candidate error rate", how, _arm(rollout, seen, "candidate_error_rate"), _pct0),
            share,
            first,
        )
        due = check_due(seen)
        out.append(
            Frame(
                "canary",
                f"Canary at {share.display}: candidate request {seen}" + (" — check" if due else ""),
                f"A share of {share.display} of guest requests goes to the candidate. The first check is due at "
                f"the candidate's request number {first.display}."
                if not due
                else "Check due: error rate first, then p95 latency, against the registered canary marks.",
                figures,
                f"{incumbent} (most requests) and {candidate} ({share.display})",
            )
        )
    trigger_text = {
        "latency": f"the candidate's p95 latency was above {max_ratio.display} times the incumbent's",
        "error_rate": f"the candidate's error rate rose more than {max_rise.display} above the incumbent's",
    }
    stored_trigger = str(detail["trigger"])
    rollback = _audit_index(rollout, "rollback")
    out.append(
        Frame(
            "rollback",
            f"Automatic rollback: {stored_trigger.replace('_', ' ')}",
            f"At the first check {trigger_text[stored_trigger]}. All traffic went back to the incumbent at once.",
            (
                s.stored(
                    "Trigger (stored)", s.MECHANICS_RUN, (rollout, "audit", rollback, "detail", "trigger"), s.plain
                ),
                s.stored(
                    "Candidate p95 (stored)",
                    s.MECHANICS_RUN,
                    (rollout, "audit", rollback, "detail", "candidate_p95_ms"),
                    s.ms,
                ),
                s.stored(
                    "Incumbent p95 (stored)",
                    s.MECHANICS_RUN,
                    (rollout, "audit", rollback, "detail", "incumbent_p95_ms"),
                    s.ms,
                ),
                max_ratio,
                s.stored(
                    "Candidate error rate (stored)",
                    s.MECHANICS_RUN,
                    (rollout, "audit", rollback, "detail", "candidate_error_rate"),
                    lambda v: s.pct(v, 0),
                ),
                max_rise,
                s.stored(
                    "Canary requests (stored)",
                    s.MECHANICS_RUN,
                    (rollout, "audit", rollback, "detail", "canary_requests"),
                    s.count,
                ),
            ),
            incumbent,
        )
    )
    how_after = f"records with part '{letter}:after_rollback': calls, and calls answered by {candidate}"
    out.append(
        Frame(
            "after",
            "After the rollback",
            "The next guest requests all went to the incumbent. The candidate answered none of them.",
            (
                _computed("Requests after the rollback", how_after, lambda: after_rollback(rollout)[0], s.count),
                _computed("Answered by the candidate", how_after, lambda: after_rollback(rollout)[1], s.count),
                s.stored("Final state (stored)", s.MECHANICS_RUN, (rollout, "final_state"), s.plain),
                s.stored("Alias points at (stored)", s.MECHANICS_RUN, (rollout, "alias_points_at"), s.plain),
            ),
            incumbent,
        )
    )
    return out


def canary_share() -> Figure:
    """The first canary step's share of traffic, as registered."""
    return s.stored("Canary share", s.GATE_MARKS, ("canary", "steps", 0), lambda v: s.pct(v, 0))


def every_figure() -> list[Figure]:
    return [figure for rollout in ROLLOUTS for frame in frames(rollout) for figure in frame.figures]
