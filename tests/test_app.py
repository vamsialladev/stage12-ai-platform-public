"""The app factory: mock mode runs end to end over HTTP; live mode refuses to start without a cap."""

from __future__ import annotations

import secrets

import pytest
from fastapi.testclient import TestClient

from aiplatform.app import create
from aiplatform.pipeline.triage import PROMPT_VERSION, SYSTEM_PROMPT, parse_label


def test_mock_mode_serves_a_triage_request_over_http() -> None:
    key = secrets.token_urlsafe(24)
    client = TestClient(create({"AIP_KEY_GUEST_REQUEST_AGENT": key}))
    assert client.get("/healthz").json()["status"] == "ok"
    body = {
        "model": "triage-default",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "There is smoke coming from the laundry room."},
        ],
        "max_tokens": 16,
        "prompt_version": PROMPT_VERSION,
    }
    response = client.post("/v1/chat/completions", json=body, headers={"Authorization": f"Bearer {key}"})
    assert response.status_code == 200
    answer = response.json()
    assert parse_label(answer["content"]) == "safety"
    assert (answer["model"], answer["provider"]) == ("triage-v1", "mock-a")
    usage = client.get("/v1/usage", headers={"Authorization": f"Bearer {key}"}).json()
    assert (usage["tenant"], usage["team"]) == ("guest-request-agent", "guest-requests")
    assert usage["spend_month_micro_usd"] == answer["usage"]["cost_micro_usd"] > 0


def test_a_tenant_without_a_key_in_the_environment_cannot_authenticate() -> None:
    client = TestClient(create({}))
    response = client.get("/v1/usage", headers={"Authorization": "Bearer anything"})
    assert response.status_code == 401


def test_live_mode_refuses_to_start_without_a_cap() -> None:
    with pytest.raises(ValueError, match="no spend without a cap"):
        create({"AIP_PROVIDER_MODE": "live"})


def test_live_providers_are_not_built_yet_even_with_a_cap() -> None:
    with pytest.raises(RuntimeError, match="not built yet"):
        create({"AIP_PROVIDER_MODE": "live", "AIP_SPEND_CAP_USD": "3"})


def test_the_registry_file_has_the_models_the_scenarios_use() -> None:
    from aiplatform import demo
    from aiplatform.registry import load_registry

    registry = load_registry(demo.MODELS_TOML)
    ids = {spec.id for spec in registry.models()}
    assert {demo.INCUMBENT, demo.GOOD_CANDIDATE, demo.OBEDIENT_CANDIDATE, demo.LATENT_CANDIDATE} <= ids
    assert registry.alias(demo.ALIAS).incumbent == demo.INCUMBENT
    assert registry.model("triage-v0").status == "retired"
