"""Guard: no spend without a cap. A tenant without a budget never reaches a provider; live mode needs a cap."""

from __future__ import annotations

import pytest

from aiplatform.quota import require_cap_for_live
from tests.helpers import make_world


def test_a_tenant_without_a_budget_is_refused_before_any_provider_call() -> None:
    world = make_world()
    response = world.chat("nobudget")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "no_spend_cap"
    assert world.provider_calls() == 0
    assert world.platform.ledger.entries() == ()


@pytest.mark.parametrize("budget", [0, -5])
def test_a_zero_or_negative_budget_is_no_budget(budget: int) -> None:
    world = make_world(tenant_overrides={"kitchen": {"budget_month_micro_usd": budget}})
    response = world.chat("kitchen")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "no_spend_cap"
    assert world.provider_calls() == 0


def test_max_tokens_is_required_so_every_call_has_a_bound() -> None:
    world = make_world()
    body = {
        "model": "assist",
        "messages": [{"role": "user", "content": "Where is the pool?"}],
        "prompt_version": "faq@1",
    }
    response = world.client.post("/v1/chat/completions", json=body, headers=world.auth("kitchen"))
    assert response.status_code == 400
    assert "max_tokens" in response.json()["error"]["message"]
    assert world.provider_calls() == 0


def test_max_tokens_above_the_ceiling_is_refused() -> None:
    world = make_world()
    assert world.chat("kitchen", max_tokens=4097).status_code == 400
    assert world.provider_calls() == 0


def test_live_mode_refuses_to_start_without_a_cap() -> None:
    with pytest.raises(ValueError, match="no spend without a cap"):
        require_cap_for_live("live", None)
    with pytest.raises(ValueError, match="no spend without a cap"):
        require_cap_for_live("live", "  ")
    with pytest.raises(ValueError, match="greater than zero"):
        require_cap_for_live("live", "0")
    with pytest.raises(ValueError, match="'mock' or 'live'"):
        require_cap_for_live("prod", "3")


def test_a_cap_is_read_in_micro_dollars_and_mock_mode_may_run_without_one() -> None:
    assert require_cap_for_live("live", "3") == 3_000_000
    assert require_cap_for_live("live", "0.25") == 250_000
    assert require_cap_for_live("mock", None) is None
    assert require_cap_for_live("mock", "1.5") == 1_500_000


def test_the_platform_cap_stops_every_tenant_once_it_is_reached() -> None:
    # One micro-dollar short of the first request's cost (36) plus a second worst-case reservation (522).
    world = make_world(platform_cap_micro_usd=522 + 36 - 1)
    assert world.chat("kitchen").status_code == 200
    calls_before = world.provider_calls()
    refused = world.chat("desk")
    assert refused.status_code == 429
    assert refused.json()["error"]["code"] == "budget_exceeded"
    assert world.provider_calls() == calls_before
    assert world.platform.quota.platform_spend_micro_usd() <= 522 + 36
