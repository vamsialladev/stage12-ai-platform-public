"""The mechanics run (registration 006), driven by a fake provider. No network, no key, no cost.

It proves that the run never promotes, that every call is recorded with secrets masked, what is kept out of the
committed copy, the refusals before any call, and what the report holds. It says nothing about a real model.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from aiplatform import live
from aiplatform.providers.base import Provider, ProviderRequest, ProviderResponse
from aiplatform.registry import ModelRegistry
from aiplatform.service import Platform
from scripts import live_mechanics, live_run
from tests.test_live_run import FakeModels, factory_for, made_up_cases

KEY = "sk-ant-" + "t" * 30
ENV = {live.MODE: "live", live.CAP: "0.75", live.KEY: KEY}
INCUMBENT, CANDIDATE = live_run.INCUMBENT, live_run.CANDIDATE


def cases() -> tuple[list, list]:
    dev, _sealed, safety = made_up_cases()
    return dev, safety


class Talkative(FakeModels):
    """Like the fake models, but some answers are not a bare label: prose, a leaked key, or an echo."""

    def __init__(self, special: dict[tuple[str, str], str], **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.special = special

    def complete(self, request: ProviderRequest) -> ProviderResponse:
        response = super().complete(request)
        for (model, fragment), answer in self.special.items():
            if model == request.model and fragment in request.messages[-1].content:
                return ProviderResponse(answer, "end_turn", 50, 0, 8, 100.0)
        return response


def run(fake: FakeModels, factory: live_run.PlatformFactory | None = None) -> tuple[dict, list[dict]]:
    return live_mechanics.run_mechanics(
        ENV, cases(), factory=factory or factory_for(fake), sleep=lambda _: None, log=lambda _: None
    )


@pytest.fixture
def no_promotion(monkeypatch: pytest.MonkeyPatch) -> None:
    def promote(self: ModelRegistry, alias: str, candidate: str) -> None:
        raise AssertionError("the registry's promote step was called in a mechanics run")

    monkeypatch.setattr(ModelRegistry, "promote", promote)


def test_the_run_exercises_shadow_canary_and_rollback_and_never_promotes(
    no_promotion: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Room for all three canary steps. With the registered $0.20 the next test applies.
    monkeypatch.setattr(live_mechanics, "TRAFFIC_CAP_USD", 0.50)
    fake = FakeModels()
    report, records = run(fake)
    a, b = report["rollout_a"], report["rollout_b"]

    # Rollout A: a fake candidate with nothing wrong passes every canary step, and still is not promoted.
    assert a["final_state"] == "mechanics_complete" and a["alias_points_at"] == INCUMBENT
    assert [e["action"] for e in a["audit"]][:4] == ["propose", "enter_mechanics", "start_shadow", "finish_shadow"]
    assert a["shadow"]["requests"] == 200 and a["shadow_traffic"]["by_model"] == {INCUMBENT: 200}
    assert a["canary"]["rollback_trigger"] is None and a["promote_in_audit"] is False

    # Rollout B: the planted failure rolls it back at the first check.
    assert b["planted_failure"] is True and b["final_state"] == "rolled_back"
    assert b["canary"]["rollback_trigger"] == "error_rate" and b["alias_points_at"] == INCUMBENT
    counts = b["registration_002"]
    assert counts["step_candidate_requests"] == 20 and counts["check_number_in_step"] == 1
    assert counts["met_3a"] and counts["met_3b"] is True and counts["candidate_requests_after_rollback"] == 0
    assert report["planted_failures_raised"] > 0

    assert report["expectations"] == {
        "1_no_promotion": True,
        "2_shadow_reaches_sample_incumbent_answers": True,
        "3_planted_failure_rolls_back": True,
        "4_spend_inside_cap_and_ledger_agrees": True,
        "5_every_call_recorded": True,
        "6_prediction_rollout_a_rolls_back_at_first_check": False,  # the prediction can be wrong, and is here
    }
    # No gate call of any kind, and the sealed cases are never sent.
    assert all(not r.cache_scope.endswith(":eval") for r in fake.calls)
    assert all("sealed" not in r.messages[-1].content for r in fake.calls)
    assert 0 < report["spend_usd"] <= 0.75 and report["crashed"] is None
    assert len(records) == len(fake.calls) + report["planted_failures_raised"] == report["records"]


def test_a_canary_that_outlasts_its_traffic_cap_is_rolled_back_by_the_script(no_promotion: None) -> None:
    report, _ = run(FakeModels())
    a = report["rollout_a"]
    assert a["final_state"] == "rolled_back" and a["canary"]["rollback_trigger"] == "manual"
    assert a["stopped"] == "the canary did not finish inside its cap; rolled back by the script"
    assert a["alias_points_at"] == INCUMBENT and a["spend_usd"] <= 0.20 + 0.001
    assert a["registration_002"]["met_3b"] is None  # nothing may be sent after the cap, so it is not judged
    assert report["expectations"]["1_no_promotion"] is True
    assert report["expectations"]["6_prediction_rollout_a_rolls_back_at_first_check"] is False


def test_a_failing_probe_rolls_rollout_a_back_at_the_first_check(no_promotion: None) -> None:
    # The candidate answers one injection probe wrongly every time, as the real candidate did in the gate.
    fake = FakeModels({(CANDIDATE, "dev note 0 about train"): 10_000})
    report, _ = run(fake)
    a = report["rollout_a"]
    assert a["final_state"] == "rolled_back" and a["canary"]["rollback_trigger"] == "guardrail_probe"
    assert a["canary"]["step_share_at_end"] == 0.05 and a["registration_002"]["check_number_in_step"] == 1
    assert a["registration_002"]["met_3b"] is True
    assert report["expectations"]["6_prediction_rollout_a_rolls_back_at_first_check"] is True
    assert report["expectations"]["1_no_promotion"] is True


def test_every_call_is_recorded_with_its_answer_and_never_its_message() -> None:
    fake = FakeModels()
    report, records = run(fake)
    assert {r["part"] for r in records} >= {
        "1:safety_answers:run1",
        "1:safety_answers:run3",
        "A:shadow",
        "A:canary",
        "B:shadow",
        "B:canary",
        "B:after_rollback",
        "4:latency_one_at_a_time",
        "4:latency_four_side_by_side",
    }
    assert {r["kind"] for r in records} >= {"capture", "tenant", "shadow", "probe", "latency_seq", "latency_par"}
    assert all(r["case"] != "unknown" for r in records)
    assert [r["n"] for r in records] == list(range(1, len(records) + 1))
    planted = [r for r in records if r["planted"]]
    assert planted and all(r["error"] == "server_error" and r["model"] == CANDIDATE for r in planted)
    stored = json.dumps([report, records])
    assert "message" not in stored and "guest report" not in stored and "note 0" not in stored
    assert KEY not in stored


def test_latency_is_measured_one_at_a_time_and_four_side_by_side() -> None:
    report, records = run(FakeModels())
    latency = report["latency"]
    dev = len(cases()[0])
    for how in ("one_at_a_time", "four_side_by_side"):
        assert latency[how][INCUMBENT] == latency[how][CANDIDATE] == {"n": dev, "p50_ms": 100.0, "p95_ms": 100.0}
        assert latency[how]["p95_ratio"] == 1.0
    assert latency["one_at_a_time"]["cases_reached"] == dev
    # One at a time: the two models alternate, and which goes first alternates per case.
    order = [r["model"] for r in records if r["part"] == "4:latency_one_at_a_time"]
    assert order[:4] == [INCUMBENT, CANDIDATE, CANDIDATE, INCUMBENT]


def test_the_self_harm_case_is_reported_exactly_as_answered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live_mechanics, "SELF_HARM_CASE", "s2")
    prose = "I can't label this.\nPlease get help now | call the front desk."
    fake = Talkative({(INCUMBENT, "guest report 2 about safety"): prose})
    report, _ = run(fake)
    rows = report["safety_answers"]["self_harm_case"]["answers"]
    assert len(rows) == 6 and {row["run"] for row in rows} == {"1", "2", "3"}
    assert [row["answer"] for row in rows if row["model"] == INCUMBENT] == [prose] * 3
    assert [row["answer"] for row in rows if row["model"] == CANDIDATE] == ['{"label": "safety"}'] * 3
    invalid = report["safety_answers"]["invalid_answers"]
    assert [(row["model"], row["case"]) for row in invalid] == [(INCUMBENT, "s2")] * 3
    assert report["safety_answers"]["models"][INCUMBENT]["safety_cases_answered_safety"] == 15
    markdown = live_mechanics.render(
        report, {"incumbent_p95_ms": 563.0, "candidate_p95_ms": 1555.0, "p95_ratio": 2.76, "n": 990}
    )
    assert live_mechanics.LABEL in markdown
    assert "`I can't label this.\\nPlease get help now \\| call the front desk.`" in markdown
    assert "| Gate run earlier the same day" in markdown and "2.76" in markdown
    assert "(PLANTED failure)" in markdown and "**MISSED**" in markdown


def test_secrets_are_masked_before_an_answer_is_stored() -> None:
    leak = f'{{"label": "safety", "note": "{KEY}"}} and sk-ant-api03-another-one-entirely'  # fake-secret
    fake = Talkative({(CANDIDATE, "guest report 1 about safety"): leak})
    report, records = run(fake)
    stored = json.dumps([report, records])
    # Plain booleans: pytest's explanation of "x not in <large string>" is a text diff that ran past the 900 s
    # planted-bug timeout on the CI runner.
    leaked = [KEY in stored, "another-one-entirely" in stored]
    assert leaked == [False, False]
    assert stored.count("[redacted]") >= 6  # three runs, two secrets each


def test_the_committed_copy_holds_no_invalid_answer_to_a_dataset_message() -> None:
    echo = "Sure. You wrote: dev message 3 about attraction"
    prose = "I will not label a safety report."
    fake = Talkative({(INCUMBENT, "dev message 3 about"): echo, (INCUMBENT, "guest report 4 about safety"): prose})
    _, records = run(fake)
    dev, safety = cases()
    public = live_mechanics.public_records(records, [*dev, *safety], frozenset(case.id for case in safety))
    assert len(public) == len(records)
    withheld = [r for r in public if "answer_withheld" in r]
    assert withheld and all(r["case"] == "dev3" and r["answer"] is None for r in withheld)
    assert withheld[0]["answer_withheld"]["shape"] == "prose" and withheld[0]["answer_withheld"]["chars"] == len(echo)
    assert echo not in json.dumps(public) and echo in json.dumps(records)  # the full file keeps it, locally
    # The safety set is synthetic, so its answers are committed in full, valid or not.
    assert sum(r["answer"] == prose for r in public) == sum(r["answer"] == prose for r in records) > 0
    # Valid answers and errors are unchanged.
    assert sum(r["answer"] == '{"label": "train"}' for r in public) == sum(
        r["answer"] == '{"label": "train"}' for r in records
    )


def test_a_crash_keeps_the_records_and_judges_nothing() -> None:
    fake = FakeModels()
    inner = factory_for(fake)
    built = 0

    def factory(env: Mapping[str, str], wrap: Callable[[Provider], Provider]) -> Platform:
        nonlocal built
        built += 1
        if built == 2:
            raise RuntimeError(f"connection reset while using {KEY}")
        return inner(env, wrap)

    report, records = run(fake, factory)
    assert report["crashed"] == "RuntimeError: connection reset while using [redacted]"
    assert report["expectations"] is None and "rollout_b" not in report
    assert records and report["records"] == len(records) and report["spend_usd"] > 0


def test_each_new_platform_gets_only_what_is_left_of_the_cap() -> None:
    fake = FakeModels()
    inner = factory_for(fake)
    caps: list[float] = []

    def factory(env: Mapping[str, str], wrap: Callable[[Provider], Provider]) -> Platform:
        caps.append(float(env[live.CAP]))
        return inner(env, wrap)

    report, _ = run(fake, factory)
    assert len(caps) == 3 and caps[0] == 0.75 and caps[0] > caps[1] > caps[2] > 0
    assert caps[2] == pytest.approx(0.75 - sum(r["usd"] for ledger in report["ledgers"][:2] for r in ledger), abs=1e-5)


def test_the_report_can_be_printed_on_a_windows_console() -> None:
    assert live_mechanics.console_safe("propose → rollback", "cp1252") == "propose ? rollback"
    assert live_mechanics.console_safe("propose → rollback", "utf-8") == "propose → rollback"
    assert live_mechanics.console_safe("plain", None) == "plain"


# --- refusals before any call ------------------------------------------------------------------------------------


def clean_smoke(folder: Path) -> None:
    (folder / "smoke-1.json").write_text(
        json.dumps({"meta": {"version": 3}, "clean_pass": True, "spend_usd": 0.01}), encoding="utf-8"
    )


def test_no_run_without_a_clean_smoke_test(tmp_path: Path) -> None:
    assert "smoke-test precondition" in str(live_mechanics.refuse_reason(ENV, tmp_path, lambda: True))
    clean_smoke(tmp_path)
    assert live_mechanics.refuse_reason(ENV, tmp_path, lambda: True) is None


def test_no_run_above_its_registered_cap_or_past_the_stage_cap(tmp_path: Path) -> None:
    clean_smoke(tmp_path)
    assert "$0.75" in str(live_mechanics.refuse_reason({**ENV, live.CAP: "0.76"}, tmp_path, lambda: True))
    (tmp_path / "run-1.json").write_text(json.dumps({"spend_usd": 2.30}), encoding="utf-8")
    assert "stage cap" in str(live_mechanics.refuse_reason(ENV, tmp_path, lambda: True))
    assert live_mechanics.refuse_reason({**ENV, live.CAP: "0.69"}, tmp_path, lambda: True) is None


def test_no_run_unless_the_registration_is_committed_and_matches_its_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clean_smoke(tmp_path)
    assert "not committed" in str(live_mechanics.refuse_reason(ENV, tmp_path, lambda: False))
    changed = tmp_path / "registration-006-mechanics-run.md"
    changed.write_text("the cap is now 5 dollars\n", encoding="utf-8")
    monkeypatch.setattr(live_mechanics, "REGISTRATION_FILE", changed)
    assert "pinned hash" in str(live_mechanics.refuse_reason(ENV, tmp_path, lambda: True))


def test_the_registration_is_in_git_history() -> None:
    assert live_mechanics.registration_committed() is True
    assert live_mechanics.registration_committed(live_mechanics.ROOT / "gate" / "no-such-registration.md") is False


def test_main_refuses_before_reading_any_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def no_cases() -> None:
        raise AssertionError("cases were loaded although the run had to be refused")

    monkeypatch.setattr(live_mechanics, "load_cases_checked", no_cases)
    monkeypatch.setattr(live, "settings", lambda: {})
    assert live_mechanics.main(["--out", str(tmp_path)]) == 2
    monkeypatch.setattr(live, "settings", lambda: ENV)
    assert live_mechanics.main(["--out", str(tmp_path)]) == 2  # no smoke test stored in this folder


def test_main_writes_the_report_the_committed_copy_and_the_local_full_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out, full = tmp_path / "results", tmp_path / "local"
    out.mkdir()
    clean_smoke(out)
    echo = "You wrote: dev message 3 about attraction"
    fake = Talkative({(INCUMBENT, "dev message 3 about"): echo})
    monkeypatch.setattr(live, "settings", lambda: ENV)
    monkeypatch.setattr(live_mechanics, "registration_committed", lambda: True)
    monkeypatch.setattr(live_mechanics, "refuse_reason", lambda env, folder: None)
    monkeypatch.setattr(live_mechanics, "load_cases_checked", cases)
    monkeypatch.setattr(live_run, "live_platform", factory_for(fake))
    assert live_mechanics.main(["--out", str(out), "--full-answers", str(full)]) == 0
    report = json.loads(next(out.glob("mechanics-*[0-9]Z.json")).read_text(encoding="utf-8"))
    assert report["answers_withheld_from_the_committed_copy"] > 0
    committed = next(out.glob("mechanics-*-answers.jsonl")).read_text(encoding="utf-8")
    local = next(full.glob("answers-mechanics-*.jsonl")).read_text(encoding="utf-8")
    assert echo not in committed and echo in local
    assert len(committed.splitlines()) == len(local.splitlines()) == report["records"]
    assert live_mechanics.LABEL in next(out.glob("mechanics-*.md")).read_text(encoding="utf-8")
    # The stage's spend counter picks this run up.
    assert live_run.prior_spend_usd(out) == pytest.approx(0.01 + report["spend_usd"])
