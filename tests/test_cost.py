"""Cost attribution: every provider call lands in the ledger with a team, and the sums are exact."""

from __future__ import annotations

import pytest

from aiplatform.clock import ManualClock
from aiplatform.cost import CostLedger, LedgerEntry, cost_micro_usd, worst_case_micro_usd
from aiplatform.quota import QuotaManager
from aiplatform.registry import AliasState, ModelSpec
from tests.helpers import START, make_world

SPEC = ModelSpec("m", "p", "1", input_price=1_000_000, cached_input_price=100_000, output_price=5_000_000)


def test_cost_is_exact_in_micro_dollars() -> None:
    assert cost_micro_usd(SPEC, 11, 0, 5) == 36
    assert cost_micro_usd(SPEC, 0, 0, 0) == 0
    assert cost_micro_usd(SPEC, 1_000_000, 0, 0) == 1_000_000  # one million input tokens = $1.00


def test_cost_rounds_up_so_the_ledger_never_under_counts() -> None:
    # 4 uncached + 7 cached + 5 output = 4 + 0.7 + 25 = 29.7 micro-dollars.
    assert cost_micro_usd(SPEC, 11, 7, 5) == 30
    cheap = ModelSpec("c", "p", "1", input_price=1, cached_input_price=1, output_price=1)
    assert cost_micro_usd(cheap, 1, 0, 0) == 1


def test_impossible_token_counts_are_rejected() -> None:
    with pytest.raises(ValueError, match="token counts"):
        cost_micro_usd(SPEC, 5, 6, 0)
    with pytest.raises(ValueError, match="token counts"):
        cost_micro_usd(SPEC, -1, 0, 0)


def test_a_long_prompt_is_billed_at_the_long_context_prices() -> None:
    tiered = ModelSpec(
        "t",
        "p",
        "1",
        input_price=100_000,
        cached_input_price=10_000,
        output_price=500_000,
        long_context_threshold=100_000,
        long_input_price=500_000,
        long_cached_input_price=50_000,
        long_output_price=2_500_000,
    )
    # At the threshold: the normal prices. 100,000 x $0.10 + 1,000 x $0.50 per million.
    assert cost_micro_usd(tiered, 100_000, 0, 1_000) == 10_000 + 500
    # One token over: the whole request at the long-context prices.
    assert cost_micro_usd(tiered, 100_001, 0, 1_000) == 50_001 + 2_500
    assert cost_micro_usd(tiered, 200_000, 100_000, 0) == 50_000 + 5_000
    # A model with a threshold but no long price for a field keeps its normal price for that field.
    partial = ModelSpec(
        "u", "p", "1", input_price=100_000, cached_input_price=10_000, output_price=500_000, long_context_threshold=10
    )
    assert cost_micro_usd(partial, 11, 0, 0) == 2  # 1.1 micro-dollars, rounded up
    # The reservation before a call sees the tier too.
    assert worst_case_micro_usd([tiered], 150_000, 16) == cost_micro_usd(tiered, 150_000, 0, 16)


def test_worst_case_uses_the_most_expensive_target() -> None:
    pricey = ModelSpec("m-b", "q", "1", input_price=2_000_000, cached_input_price=0, output_price=10_000_000)
    assert worst_case_micro_usd([SPEC, pricey], 11, 50) == 522
    assert worst_case_micro_usd([SPEC], 11, 50) == 261


def test_the_ledger_refuses_an_entry_without_a_team() -> None:
    with pytest.raises(ValueError, match="needs a team"):
        CostLedger().record(LedgerEntry("r", "t", "", "p", "m", 1, 0, 1, 1))


def test_every_provider_call_is_attributed_and_the_total_matches_provider_usage() -> None:
    world = make_world()
    responses = []
    for index in range(6):
        responses.append(world.chat("kitchen", text=f"Kitchen question number {index}").json())
    for index in range(4):
        responses.append(world.chat("desk", text=f"Desk question {index}").json())
    world.provider_a.set_outage(True)
    responses.append(world.chat("desk", text="Desk question during the outage").json())

    entries = world.platform.ledger.entries()
    assert len(entries) == 11
    assert all(entry.team for entry in entries)
    assert {(entry.tenant, entry.team) for entry in entries} == {("kitchen", "knowledge"), ("desk", "guest-requests")}

    # Recompute every cost from the usage the provider reported, independently of the ledger.
    recomputed = 0
    for body in responses:
        spec = world.registry.model(body["model"])
        usage = body["usage"]
        recomputed += cost_micro_usd(spec, usage["input_tokens"], usage["cached_input_tokens"], usage["output_tokens"])
    assert world.platform.ledger.total_micro_usd() == recomputed
    assert sum(body["usage"]["cost_micro_usd"] for body in responses) == recomputed


def test_the_admin_report_is_the_ledger_summed_by_team_and_model() -> None:
    world = make_world()
    for index in range(3):
        world.chat("kitchen", text=f"Kitchen question number {index}")
    world.chat("desk", text="One desk question")
    world.chat("kitchen", model="m-solo", text="A question for the solo model")
    report = world.client.get("/v1/admin/costs", headers=world.auth("admin")).json()

    assert [team["team"] for team in report["teams"]] == ["guest-requests", "knowledge"]
    assert report["total_micro_usd"] == sum(team["cost_micro_usd"] for team in report["teams"])
    assert report["total_micro_usd"] == world.platform.ledger.total_micro_usd()
    knowledge = report["teams"][1]
    assert knowledge["requests"] == 4
    assert [model["model"] for model in knowledge["by_model"]] == ["m-main", "m-solo"]
    assert knowledge["cost_micro_usd"] == sum(model["cost_micro_usd"] for model in knowledge["by_model"])
    assert knowledge["input_tokens"] == sum(
        e.input_tokens for e in world.platform.ledger.entries() if e.team == "knowledge"
    )


def test_a_tenants_usage_matches_its_ledger_entries() -> None:
    world = make_world()
    for index in range(5):
        world.chat("kitchen", text=f"Kitchen question number {index}")
    world.chat("desk")
    usage = world.client.get("/v1/usage", headers=world.auth("kitchen")).json()
    ledger_spend = sum(entry.micro_usd for entry in world.platform.ledger.entries() if entry.tenant == "kitchen")
    assert usage["spend_month_micro_usd"] == ledger_spend


def test_shadow_traffic_is_billed_to_the_platform_team_not_the_tenant() -> None:
    world = make_world()
    world.registry.set_shadow("assist", "m-next")
    body = world.chat("kitchen").json()
    assert body["model"] == "m-main"
    entries = world.platform.ledger.entries()
    assert [(entry.team, entry.model, entry.kind) for entry in entries] == [
        ("knowledge", "m-main", "request"),
        ("platform", "m-next", "shadow"),
    ]
    usage = world.client.get("/v1/usage", headers=world.auth("kitchen")).json()
    assert usage["spend_month_micro_usd"] == entries[0].micro_usd


def test_platform_traffic_checks_the_cap_before_spending() -> None:
    quota = QuotaManager(ManualClock(START), platform_cap_micro_usd=100)
    assert quota.platform_can_spend(100)
    quota.charge_platform(60)
    assert quota.platform_can_spend(40)
    assert not quota.platform_can_spend(41)
    assert QuotaManager(ManualClock(START)).platform_can_spend(10**12)  # no platform cap set (mock mode)


def test_shadow_is_skipped_when_the_platform_cap_has_no_room() -> None:
    # m-solo has no fallback, so a tenant request reserves 261. After it settles (36), the shadow's worst case
    # (261) no longer fits under a cap of 290, so the copy is not sent.
    world = make_world(platform_cap_micro_usd=290)
    world.registry._aliases["assist"] = AliasState(incumbent="m-solo", shadow="m-next")
    assert world.chat("kitchen").status_code == 200
    assert [entry.kind for entry in world.platform.ledger.entries()] == ["request"]
    assert world.provider_a.calls == 1
