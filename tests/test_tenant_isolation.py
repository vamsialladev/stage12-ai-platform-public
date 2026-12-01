"""Guard: tenant isolation. A tenant is who its key says it is, and sees only its own data."""

from __future__ import annotations

import pytest

from aiplatform.errors import GatewayError
from aiplatform.tenants import Tenant, TenantDirectory, hash_key
from tests.helpers import make_world


def test_missing_malformed_and_unknown_keys_get_the_same_401() -> None:
    world = make_world()
    bodies = []
    for headers in (
        {},
        {"Authorization": "Basic abc"},
        {"Authorization": "Bearer "},
        {"Authorization": "Bearer not-a-real-key"},
        {"Authorization": world.keys["kitchen"]},  # the key without the scheme
    ):
        response = world.client.get("/v1/usage", headers=headers)
        assert response.status_code == 401
        body = response.json()["error"]
        bodies.append((body["code"], body["message"]))
    assert set(bodies) == {("unauthenticated", "Missing or unknown API key.")}
    assert world.provider_calls() == 0


def test_a_valid_key_maps_to_its_own_tenant_only() -> None:
    world = make_world()
    assert world.client.get("/v1/usage", headers=world.auth("kitchen")).json()["tenant"] == "kitchen"
    assert world.client.get("/v1/usage", headers=world.auth("desk")).json()["tenant"] == "desk"


def test_a_key_hash_is_not_accepted_as_a_key() -> None:
    world = make_world()
    stolen_hash = hash_key(world.keys["kitchen"])
    response = world.client.get("/v1/usage", headers={"Authorization": f"Bearer {stolen_hash}"})
    assert response.status_code == 401


def test_usage_is_the_callers_own() -> None:
    world = make_world()
    assert world.chat("kitchen").status_code == 200
    kitchen = world.client.get("/v1/usage", headers=world.auth("kitchen")).json()
    desk = world.client.get("/v1/usage", headers=world.auth("desk")).json()
    assert kitchen["requests_this_minute"] == 1
    assert kitchen["spend_month_micro_usd"] == 36
    assert desk["requests_this_minute"] == 0
    assert desk["tokens_today"] == 0
    assert desk["spend_month_micro_usd"] == 0


def test_usage_cannot_be_asked_for_another_tenant() -> None:
    world = make_world()
    world.chat("kitchen")
    response = world.client.get("/v1/usage?tenant=kitchen", headers=world.auth("desk"))
    assert response.json()["tenant"] == "desk"
    assert response.json()["spend_month_micro_usd"] == 0


def test_models_list_shows_only_what_the_tenant_may_use() -> None:
    world = make_world(tenant_overrides={"desk": {"allowed_models": frozenset({"assist"})}})
    desk = world.client.get("/v1/models", headers=world.auth("desk")).json()["data"]
    assert [(m["id"], m["aliases"]) for m in desk] == [("m-main", ["assist"])]
    kitchen = {m["id"] for m in world.client.get("/v1/models", headers=world.auth("kitchen")).json()["data"]}
    assert "m-next" not in kitchen
    assert {"m-main", "m-solo"} <= kitchen


def test_a_model_the_tenant_may_not_use_is_refused_before_any_provider_call() -> None:
    world = make_world(tenant_overrides={"desk": {"allowed_models": frozenset({"assist"})}})
    response = world.chat("desk", model="m-solo")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "model_not_allowed"
    assert world.provider_calls() == 0


def test_admin_costs_need_the_admin_role() -> None:
    world = make_world()
    world.chat("kitchen")
    refused = world.client.get("/v1/admin/costs", headers=world.auth("kitchen"))
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "admin_only"
    assert "teams" not in refused.json()
    allowed = world.client.get("/v1/admin/costs", headers=world.auth("admin"))
    assert allowed.status_code == 200
    assert [team["team"] for team in allowed.json()["teams"]] == ["knowledge"]


def test_the_team_comes_from_the_tenant_record_not_the_request() -> None:
    world = make_world()
    body = {
        "model": "assist",
        "messages": [{"role": "user", "content": "Where is the pool?"}],
        "max_tokens": 50,
        "prompt_version": "faq@1",
        "team": "guest-requests",
        "tenant": "desk",
    }
    response = world.client.post("/v1/chat/completions", json=body, headers=world.auth("kitchen"))
    assert response.status_code == 200
    entries = world.platform.ledger.entries()
    assert [(entry.tenant, entry.team) for entry in entries] == [("kitchen", "knowledge")]


def test_error_bodies_never_contain_the_key() -> None:
    world = make_world()
    key = world.keys["kitchen"]
    response = world.client.get("/v1/admin/costs", headers=world.auth("kitchen"))
    assert key not in response.text
    assert hash_key(key) not in response.text


def test_duplicate_tenant_ids_are_rejected() -> None:
    tenant = Tenant("a", "team", (hash_key("k"),), 1, 1, 1)
    with pytest.raises(ValueError, match="duplicate tenant"):
        TenantDirectory([tenant, tenant])


def test_key_rotation_accepts_both_keys_until_the_old_hash_is_removed() -> None:
    old, new = "old-key-value", "new-key-value"
    both = TenantDirectory([Tenant("a", "team", (hash_key(old), hash_key(new)), 1, 1, 1)])
    assert both.authenticate(f"Bearer {old}").id == "a"
    assert both.authenticate(f"Bearer {new}").id == "a"
    only_new = TenantDirectory([Tenant("a", "team", (hash_key(new),), 1, 1, 1)])
    with pytest.raises(GatewayError, match="401"):
        only_new.authenticate(f"Bearer {old}")
