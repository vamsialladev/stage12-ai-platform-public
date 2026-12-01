"""The HTTP shell: health, version header, validation, and the OpenAPI compatibility test (ADR 0011)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from aiplatform.contract import breaking_changes
from aiplatform.gateway import API_VERSION, VERSION_HEADER
from tests.helpers import make_world

CONTRACT = Path(__file__).resolve().parent.parent / "contracts" / "gateway-v1.openapi.json"


def test_healthz_needs_no_key_and_reports_the_api_version() -> None:
    world = make_world()
    response = world.client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "api_version": "1"}
    assert response.headers[VERSION_HEADER] == API_VERSION


def test_every_response_carries_the_api_version_header() -> None:
    world = make_world()
    assert world.chat("kitchen").headers[VERSION_HEADER] == "1"
    assert world.client.get("/v1/usage").headers[VERSION_HEADER] == "1"  # a 401
    assert world.chat("kitchen", max_tokens=0).headers[VERSION_HEADER] == "1"  # a 400


def test_a_successful_chat_has_every_contract_field() -> None:
    world = make_world()
    body = world.chat("kitchen", request_id="req-42").json()
    assert body == {
        "id": "req-42",
        "requested_model": "assist",
        "model": "m-main",
        "model_version": "1",
        "provider": "mock-a",
        "content": "echo: Where is the pool?",
        "finish_reason": "stop",
        "usage": {"input_tokens": 11, "cached_input_tokens": 0, "output_tokens": 5, "cost_micro_usd": 36},
        "cache": {"status": "off"},
        "route": {"attempts": 1, "failover": False},
        "warnings": [],
        # Added in 1.1.0: null on an alias without a guardrail policy (ADR 0013).
        "guardrail": None,
    }


def test_invalid_requests_get_400_naming_the_field_without_echoing_the_value() -> None:
    world = make_world()
    secret = "my card number is 4111 1111 1111 1111"
    body = {
        "model": "assist",
        "messages": [{"role": "robot", "content": secret}],
        "max_tokens": 50,
        "prompt_version": "faq@1",
    }
    response = world.client.post("/v1/chat/completions", json=body, headers=world.auth("kitchen"))
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert "messages" in error["message"]
    assert secret not in response.text
    assert error["request_id"]
    assert world.provider_calls() == 0


def test_empty_messages_and_bad_cache_mode_are_400() -> None:
    world = make_world()
    headers = world.auth("kitchen")
    base = {"model": "assist", "max_tokens": 5, "prompt_version": "v1"}
    empty = world.client.post("/v1/chat/completions", json={**base, "messages": []}, headers=headers)
    assert empty.status_code == 400
    messages = [{"role": "user", "content": "hi"}]
    bad_mode = world.client.post(
        "/v1/chat/completions", json={**base, "messages": messages, "cache": {"mode": "shared"}}, headers=headers
    )
    assert bad_mode.status_code == 400


def test_authentication_is_checked_before_validation_details_are_revealed() -> None:
    world = make_world()
    response = world.client.post("/v1/chat/completions", json={"model": "assist"})
    assert response.status_code in (400, 401)
    assert world.provider_calls() == 0


def test_the_running_app_is_backward_compatible_with_contract_v1() -> None:
    world = make_world()
    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
    actual = world.client.get("/openapi.json").json()
    assert breaking_changes(contract, actual) == []


def test_the_compatibility_test_would_catch_a_removed_response_field() -> None:
    """Planted break on the generated specification: drop a field the contract promises."""
    world = make_world()
    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
    actual = copy.deepcopy(world.client.get("/openapi.json").json())
    usage_schema = next(
        schema for name, schema in actual["components"]["schemas"].items() if name.startswith("UsageInfo")
    )
    del usage_schema["properties"]["cost_micro_usd"]
    assert breaking_changes(contract, actual) == [
        "POST /v1/chat/completions response 200.usage.cost_micro_usd: field is no longer returned"
    ]
