"""Guard: failover. Retryable failures move to the next target; non-retryable ones do not; open breakers are skipped."""

from __future__ import annotations

from aiplatform.breaker import CLOSED, HALF_OPEN, OPEN
from tests.helpers import make_world


def test_a_primary_outage_is_served_by_the_fallback() -> None:
    world = make_world()
    world.provider_a.set_outage(True)
    response = world.chat("kitchen")
    assert response.status_code == 200
    body = response.json()
    assert body["model"] == "m-main-b"
    assert body["provider"] == "mock-b"
    assert body["requested_model"] == "assist"
    assert body["route"] == {"attempts": 2, "failover": True}
    assert any("fallback" in warning for warning in body["warnings"])
    assert (world.provider_a.calls, world.provider_b.calls) == (1, 1)


def test_the_fallback_is_billed_at_its_own_price() -> None:
    world = make_world()
    world.provider_a.set_outage(True)
    body = world.chat("kitchen").json()
    # 11 input x $2/M + 5 output x $10/M on m-main-b.
    assert body["usage"]["cost_micro_usd"] == 72
    assert [entry.model for entry in world.platform.ledger.entries()] == ["m-main-b"]


def test_a_healthy_primary_is_used_and_the_fallback_is_not_called() -> None:
    world = make_world()
    body = world.chat("kitchen").json()
    assert body["route"] == {"attempts": 1, "failover": False}
    assert (world.provider_a.calls, world.provider_b.calls) == (1, 0)


def test_a_non_retryable_error_is_returned_without_trying_the_fallback() -> None:
    world = make_world()
    # mock-a answers "bad request" for m-missing. That would fail on any provider, so the fallback is not tried.
    response = world.chat("kitchen", model="m-missing")
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "provider_error"
    assert world.provider_b.calls == 0
    assert world.platform.breaker.state("mock-a/m-missing") == CLOSED


def test_a_rate_limited_primary_fails_over() -> None:
    world = make_world(rate_limit_a=1)
    assert world.chat("kitchen").json()["provider"] == "mock-a"
    second = world.chat("kitchen").json()
    assert second["provider"] == "mock-b"
    assert second["route"]["failover"] is True


def test_the_breaker_opens_after_three_failures_and_then_skips_the_provider() -> None:
    world = make_world()
    world.provider_a.set_outage(True)
    for _ in range(3):
        assert world.chat("kitchen").json()["route"]["attempts"] == 2
    assert world.platform.breaker.state("mock-a/m-main") == OPEN
    assert world.provider_a.calls == 3
    fourth = world.chat("kitchen").json()
    assert fourth["route"] == {"attempts": 1, "failover": True}
    assert world.provider_a.calls == 3  # skipped: the dead provider is not called again


def test_after_the_cool_down_one_trial_call_closes_the_breaker_on_success() -> None:
    world = make_world()
    world.provider_a.set_outage(True)
    for _ in range(3):
        world.chat("kitchen")
    world.provider_a.set_outage(False)
    assert world.chat("kitchen").json()["provider"] == "mock-b"  # still open
    world.clock.advance(30)
    assert world.platform.breaker.state("mock-a/m-main") == HALF_OPEN
    recovered = world.chat("kitchen").json()
    assert recovered["provider"] == "mock-a"
    assert recovered["route"]["failover"] is False
    assert world.platform.breaker.state("mock-a/m-main") == CLOSED


def test_a_failed_trial_call_opens_the_breaker_again() -> None:
    world = make_world()
    world.provider_a.set_outage(True)
    for _ in range(3):
        world.chat("kitchen")
    world.clock.advance(30)
    calls_before = world.provider_a.calls
    assert world.chat("kitchen").json()["provider"] == "mock-b"
    assert world.provider_a.calls == calls_before + 1
    assert world.platform.breaker.state("mock-a/m-main") == OPEN
    assert world.chat("kitchen").json()["route"]["attempts"] == 1
    assert world.provider_a.calls == calls_before + 1


def test_when_every_target_is_down_the_answer_is_503_with_retry_after() -> None:
    world = make_world()
    world.provider_a.set_outage(True)
    world.provider_b.set_outage(True)
    response = world.chat("kitchen")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "no_provider_available"
    assert int(response.headers["Retry-After"]) >= 1


def test_a_model_without_a_fallback_fails_with_503_during_an_outage() -> None:
    world = make_world()
    world.provider_a.set_outage(True)
    assert world.chat("kitchen", model="m-solo").status_code == 503
    assert world.provider_b.calls == 0


def test_a_scheduled_outage_window_is_bridged_and_then_recovers() -> None:
    world = make_world()
    start = world.clock.now() + 10
    world.provider_a.schedule_outage(start, start + 120)
    assert world.chat("kitchen").json()["provider"] == "mock-a"
    world.clock.advance(15)
    assert world.chat("kitchen").json()["provider"] == "mock-b"
    world.clock.advance(200)
    assert world.chat("kitchen").json()["provider"] == "mock-a"


def test_outage_scenario_every_valid_request_is_answered_while_the_primary_is_down() -> None:
    """Plan metric S2: valid requests answered without a 5xx while the primary provider is down."""
    world = make_world()
    world.provider_a.set_outage(True)
    statuses = []
    for index in range(200):
        statuses.append(world.chat("kitchen", text=f"Question number {index}").status_code)
        world.clock.advance(1)
    answered = sum(1 for status in statuses if status == 200)
    assert answered == 200
    # The baseline (an app calling mock-a directly, no failover) fails every one of these requests.
    assert world.provider_b.calls == 200
