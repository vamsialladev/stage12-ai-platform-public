"""Guard: quota enforcement. Requests per minute, tokens per day and the monthly budget each refuse with 429."""

from __future__ import annotations

from tests.helpers import make_world

# One default request: 11 input tokens (7 system + 4 user), 5 output tokens ("echo: Where is the pool?").
# On m-main that costs 11 x $1/M + 5 x $5/M = 36 micro-dollars. The worst case reserved before the call, with
# max_tokens 50 and the pricier fallback on the route, is 11 x $2/M + 50 x $10/M = 522 micro-dollars.
REQUEST_COST = 36
WORST_CASE = 522
TOKENS = 16
WORST_TOKENS = 61


def test_requests_per_minute_is_enforced_and_resets() -> None:
    world = make_world(tenant_overrides={"kitchen": {"requests_per_minute": 3}})
    assert [world.chat("kitchen").status_code for _ in range(3)] == [200, 200, 200]
    calls_before = world.provider_calls()
    refused = world.chat("kitchen")
    assert refused.status_code == 429
    assert refused.json()["error"]["code"] == "rate_limited"
    assert int(refused.headers["Retry-After"]) >= 1
    assert world.provider_calls() == calls_before
    world.clock.advance(60)
    assert world.chat("kitchen").status_code == 200


def test_one_tenants_rate_limit_does_not_touch_another_tenant() -> None:
    world = make_world(tenant_overrides={"kitchen": {"requests_per_minute": 1}})
    assert world.chat("kitchen").status_code == 200
    assert world.chat("kitchen").status_code == 429
    assert world.chat("desk").status_code == 200


def test_tokens_per_day_is_enforced_and_resets_at_midnight_utc() -> None:
    # Room for one request's worst case (61 tokens) after the first request's real usage (16), but not a third.
    world = make_world(tenant_overrides={"kitchen": {"tokens_per_day": TOKENS + WORST_TOKENS + 10}})
    assert world.chat("kitchen").status_code == 200
    assert world.chat("kitchen").status_code == 200
    calls_before = world.provider_calls()
    refused = world.chat("kitchen")
    assert refused.status_code == 429
    assert refused.json()["error"]["code"] == "quota_exceeded"
    assert world.provider_calls() == calls_before
    world.clock.advance(12 * 3600)
    assert world.chat("kitchen").status_code == 200


def test_monthly_budget_is_enforced_before_the_provider_is_called() -> None:
    # One micro-dollar short of the first request's cost plus a second worst-case reservation.
    world = make_world(tenant_overrides={"kitchen": {"budget_month_micro_usd": WORST_CASE + REQUEST_COST - 1}})
    assert world.chat("kitchen").status_code == 200
    calls_before = world.provider_calls()
    refused = world.chat("kitchen")
    assert refused.status_code == 429
    assert refused.json()["error"]["code"] == "budget_exceeded"
    assert world.provider_calls() == calls_before
    usage = world.client.get("/v1/usage", headers=world.auth("kitchen")).json()
    assert usage["spend_month_micro_usd"] <= usage["budget_month_micro_usd"]


def test_the_reservation_is_the_worst_case_not_the_expected_cost() -> None:
    # The real cost (36) would fit, but the worst case (522) does not, so the call is refused.
    world = make_world(tenant_overrides={"kitchen": {"budget_month_micro_usd": WORST_CASE - 1}})
    refused = world.chat("kitchen")
    assert refused.status_code == 429
    assert world.provider_calls() == 0


def test_settling_replaces_the_reservation_with_the_real_cost() -> None:
    world = make_world(tenant_overrides={"kitchen": {"budget_month_micro_usd": 10_000}})
    assert world.chat("kitchen").status_code == 200
    usage = world.client.get("/v1/usage", headers=world.auth("kitchen")).json()
    assert usage["spend_month_micro_usd"] == REQUEST_COST
    assert usage["remaining_month_micro_usd"] == 10_000 - REQUEST_COST
    assert usage["tokens_today"] == TOKENS


def test_a_failed_call_releases_its_reservation_and_spends_nothing() -> None:
    world = make_world(tenant_overrides={"kitchen": {"budget_month_micro_usd": 10_000}})
    world.provider_a.set_outage(True)
    world.provider_b.set_outage(True)
    assert world.chat("kitchen").status_code == 503
    usage = world.client.get("/v1/usage", headers=world.auth("kitchen")).json()
    assert usage["spend_month_micro_usd"] == 0
    assert usage["remaining_month_micro_usd"] == 10_000
    assert usage["tokens_today"] == 0
    assert world.platform.ledger.entries() == ()


def test_the_budget_resets_in_a_new_month() -> None:
    world = make_world(tenant_overrides={"kitchen": {"budget_month_micro_usd": WORST_CASE + REQUEST_COST - 1}})
    assert world.chat("kitchen").status_code == 200
    assert world.chat("kitchen").status_code == 429
    world.clock.advance(4 * 24 * 3600)  # 2026-11-28 -> 2026-12-02
    assert world.chat("kitchen").status_code == 200


def test_a_cache_hit_counts_as_a_request_but_spends_nothing() -> None:
    world = make_world(tenant_overrides={"kitchen": {"requests_per_minute": 2}})
    assert world.chat("kitchen", cache="exact").json()["cache"]["status"] == "miss"
    hit = world.chat("kitchen", cache="exact")
    assert hit.json()["cache"]["status"] == "hit_exact"
    assert hit.json()["usage"]["cost_micro_usd"] == 0
    assert world.chat("kitchen", cache="exact").status_code == 429
    usage = world.client.get("/v1/usage", headers=world.auth("kitchen")).json()
    assert usage["spend_month_micro_usd"] == REQUEST_COST
