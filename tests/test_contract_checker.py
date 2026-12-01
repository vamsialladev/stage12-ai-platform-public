"""The OpenAPI compatibility checker, proven with planted breaking changes on the committed contract."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from aiplatform.contract import breaking_changes

CONTRACT_PATH = Path(__file__).resolve().parent.parent / "contracts" / "gateway-v1.openapi.json"


@pytest.fixture
def contract() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
    return loaded


def test_contract_is_compatible_with_itself(contract: dict[str, Any]) -> None:
    assert breaking_changes(contract, copy.deepcopy(contract)) == []


def test_additions_are_allowed(contract: dict[str, Any]) -> None:
    actual = copy.deepcopy(contract)
    schemas = actual["components"]["schemas"]
    actual["paths"]["/v1/new"] = {"get": {"responses": {"200": {"description": "new"}}}}
    schemas["ChatRequest"]["properties"]["temperature"] = {"type": "number"}
    schemas["ChatResponse"]["properties"]["trace_id"] = {"type": "string"}
    schemas["Message"]["properties"]["role"]["enum"].append("tool")
    actual["paths"]["/v1/chat/completions"]["post"]["responses"]["422"] = {"description": "extra"}
    assert breaking_changes(contract, actual) == []


def test_removed_path_is_breaking(contract: dict[str, Any]) -> None:
    actual = copy.deepcopy(contract)
    del actual["paths"]["/v1/usage"]
    assert breaking_changes(contract, actual) == ["/v1/usage: path removed"]


def test_removed_method_is_breaking(contract: dict[str, Any]) -> None:
    actual = copy.deepcopy(contract)
    actual["paths"]["/v1/models"] = {"post": actual["paths"]["/v1/models"]["get"]}
    assert breaking_changes(contract, actual) == ["GET /v1/models: method removed"]


def test_removed_response_status_is_breaking(contract: dict[str, Any]) -> None:
    actual = copy.deepcopy(contract)
    del actual["paths"]["/v1/chat/completions"]["post"]["responses"]["429"]
    assert breaking_changes(contract, actual) == ["POST /v1/chat/completions: response 429 removed"]


def test_removed_response_field_is_breaking(contract: dict[str, Any]) -> None:
    actual = copy.deepcopy(contract)
    del actual["components"]["schemas"]["UsageInfo"]["properties"]["cost_micro_usd"]
    problems = breaking_changes(contract, actual)
    assert problems == ["POST /v1/chat/completions response 200.usage.cost_micro_usd: field is no longer returned"]


def test_new_required_request_field_is_breaking(contract: dict[str, Any]) -> None:
    actual = copy.deepcopy(contract)
    schema = actual["components"]["schemas"]["ChatRequest"]
    schema["properties"]["team"] = {"type": "string"}
    schema["required"].append("team")
    assert breaking_changes(contract, actual) == ["POST /v1/chat/completions request.team: new required request field"]


def test_changed_response_type_is_breaking(contract: dict[str, Any]) -> None:
    actual = copy.deepcopy(contract)
    actual["components"]["schemas"]["RouteInfo"]["properties"]["attempts"] = {"type": "string"}
    problems = breaking_changes(contract, actual)
    assert len(problems) == 1
    assert "response 200.route.attempts" in problems[0]


def test_changed_request_type_is_breaking(contract: dict[str, Any]) -> None:
    actual = copy.deepcopy(contract)
    actual["components"]["schemas"]["ChatRequest"]["properties"]["max_tokens"] = {"type": "string"}
    problems = breaking_changes(contract, actual)
    assert problems == ["POST /v1/chat/completions request.max_tokens: no longer accepts type ['integer']"]


def test_removed_request_enum_value_is_breaking(contract: dict[str, Any]) -> None:
    actual = copy.deepcopy(contract)
    actual["components"]["schemas"]["CacheRequest"]["properties"]["mode"]["enum"] = ["off", "exact"]
    problems = breaking_changes(contract, actual)
    assert problems == ["POST /v1/chat/completions request.cache.mode: no longer accepts value(s) ['semantic']"]


def test_response_field_no_longer_guaranteed_is_breaking(contract: dict[str, Any]) -> None:
    actual = copy.deepcopy(contract)
    actual["components"]["schemas"]["ChatResponse"]["required"].remove("warnings")
    problems = breaking_changes(contract, actual)
    assert problems == ["POST /v1/chat/completions response 200.warnings: response field is no longer guaranteed"]


def test_array_that_stops_being_an_array_is_breaking(contract: dict[str, Any]) -> None:
    actual = copy.deepcopy(contract)
    actual["components"]["schemas"]["ModelList"]["properties"]["data"] = {"type": "array"}
    assert breaking_changes(contract, actual) == [
        "GET /v1/models response 200.data: is no longer an array of the contract's item type"
    ]


def test_removed_request_body_and_json_response_are_breaking(contract: dict[str, Any]) -> None:
    actual = copy.deepcopy(contract)
    operation = actual["paths"]["/v1/chat/completions"]["post"]
    del operation["requestBody"]
    operation["responses"]["200"] = {"description": "no body"}
    assert breaking_changes(contract, actual) == [
        "POST /v1/chat/completions: request body removed",
        "POST /v1/chat/completions: response 200 has no JSON body",
    ]


def test_single_all_of_and_const_are_understood(contract: dict[str, Any]) -> None:
    actual = copy.deepcopy(contract)
    schemas = actual["components"]["schemas"]
    schemas["ChatRequest"]["properties"]["cache"] = {"allOf": [{"$ref": "#/components/schemas/CacheRequest"}]}
    schemas["CacheRequest"]["properties"]["mode"] = {"type": "string", "const": "off"}
    assert breaking_changes(contract, actual) == [
        "POST /v1/chat/completions request.cache.mode: no longer accepts value(s) ['exact', 'semantic']"
    ]


def test_reference_loop_is_reported(contract: dict[str, Any]) -> None:
    actual = copy.deepcopy(contract)
    actual["components"]["schemas"]["Health"] = {"$ref": "#/components/schemas/Health"}
    with pytest.raises(ValueError, match="reference loop"):
        breaking_changes(contract, actual)


def test_nullable_written_as_any_of_matches_type_list(contract: dict[str, Any]) -> None:
    actual = copy.deepcopy(contract)
    actual["components"]["schemas"]["ModelInfo"]["properties"]["retirement_date"] = {
        "anyOf": [{"type": "string"}, {"type": "null"}]
    }
    assert breaking_changes(contract, actual) == []
