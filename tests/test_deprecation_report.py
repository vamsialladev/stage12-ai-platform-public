"""The deprecation report: fixed in time, and loud when an alias points at a model that retires soon."""

from __future__ import annotations

from datetime import date

import pytest

from scripts import deprecation_report


def test_nothing_is_at_risk_90_days_before_the_first_retirement() -> None:
    assert deprecation_report.main(["--today", "2026-11-28", "--days", "90"]) == 0


def test_the_default_alias_is_flagged_once_its_model_is_inside_the_window(capsys: pytest.CaptureFixture[str]) -> None:
    # triage-v1 retires on 2027-04-30; triage-default points at it.
    assert deprecation_report.main(["--today", "2026-11-28", "--days", "180"]) == 1
    printed = capsys.readouterr().out
    assert "triage-v1 (mock-a) retires 2027-04-30 in 153 days; aliases: triage-default" in printed
    assert "triage-v1-b (mock-b) retires 2027-04-30 in 153 days; no alias points at it" in printed
    assert "ACTION" in printed
    assert "triage-v0" not in printed  # already retired, so no longer "retiring"


def test_a_retirement_floor_without_a_date_is_listed_as_watch_and_changes_no_exit_code() -> None:
    from aiplatform.live import LIVE_MODELS_TOML
    from aiplatform.registry import load_registry

    registry = load_registry(LIVE_MODELS_TOML)
    old = registry.model("claude-haiku-4-5")
    # The provider's note is a floor that has passed. The model is still active and still routed.
    assert old.retirement_not_before == date(2026, 10, 15) and old.retirement_date is None
    assert old.status_on(date(2026, 11, 29)) == "active"
    lines, at_risk = deprecation_report.report_lines(registry, date(2026, 11, 29), 90)
    assert at_risk is False
    assert lines[-1] == (
        "WATCH: claude-haiku-4-5 (anthropic) retirement not sooner than 2026-10-15 (passed), "
        "no retirement date announced; aliases: service-default, triage-default"
    )
    # Far enough ahead of the floor, nothing is listed; inside the window it is, with the days left.
    assert deprecation_report.watch_lines(registry, date(2026, 1, 1), 90) == []
    assert "(in 14 days)" in deprecation_report.watch_lines(registry, date(2026, 10, 1), 90)[0]


def test_the_live_registry_records_the_long_context_tier() -> None:
    from aiplatform.live import LIVE_MODELS_TOML
    from aiplatform.registry import load_registry

    new = load_registry(LIVE_MODELS_TOML).model("claude-haiku-5-5")
    assert new.prices_for(100_000) == (100_000, 10_000, 500_000)
    assert new.prices_for(100_001) == (500_000, 50_000, 2_500_000)


def test_report_lines_without_matches() -> None:
    from aiplatform.registry import ModelRegistry

    lines, at_risk = deprecation_report.report_lines(ModelRegistry([], {}), date(2026, 11, 28), 30)
    assert lines == ["Models retiring within 30 days of 2026-11-28:", "  none"]
    assert at_risk is False
