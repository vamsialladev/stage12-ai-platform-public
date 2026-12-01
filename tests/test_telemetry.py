"""OpenTelemetry GenAI traces: the right spans and attributes, and never any content or key material."""

from __future__ import annotations

from typing import Any

from aiplatform import telemetry as t
from aiplatform.tenants import hash_key
from tests.helpers import SYSTEM_PROMPT, World, make_world


def spans_by_name(world: World) -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {}
    for span in world.exporter.get_finished_spans():
        out.setdefault(span.name, []).append(span)
    return out


def test_one_gateway_span_and_one_genai_span_per_attempt() -> None:
    world = make_world()
    body = world.chat("kitchen", request_id="req-123").json()
    spans = spans_by_name(world)
    assert set(spans) == {t.GATEWAY_SPAN, "chat m-main"}

    gateway = spans[t.GATEWAY_SPAN][0].attributes
    assert gateway[t.AIP_REQUEST_ID] == "req-123"
    assert gateway[t.AIP_TENANT_ID] == "kitchen"
    assert gateway[t.AIP_TEAM] == "knowledge"
    assert gateway[t.AIP_REQUESTED_MODEL] == "assist"
    assert gateway[t.AIP_PROMPT_VERSION] == "faq@1"
    assert gateway[t.AIP_CACHE_STATUS] == "off"
    assert gateway[t.AIP_ROUTE_ATTEMPTS] == 1
    assert gateway[t.AIP_ROUTE_FAILOVER] is False
    assert gateway[t.AIP_COST_MICRO_USD] == body["usage"]["cost_micro_usd"]
    assert gateway[t.AIP_HTTP_STATUS] == 200

    attempt = spans["chat m-main"][0]
    assert attempt.attributes[t.GEN_AI_OPERATION_NAME] == "chat"
    assert attempt.attributes[t.GEN_AI_PROVIDER_NAME] == "mock-a"
    assert attempt.attributes[t.GEN_AI_REQUEST_MODEL] == "m-main"
    assert attempt.attributes[t.GEN_AI_RESPONSE_MODEL] == "m-main"
    assert attempt.attributes[t.GEN_AI_REQUEST_MAX_TOKENS] == 50
    assert attempt.attributes[t.GEN_AI_USAGE_INPUT_TOKENS] == 11
    assert attempt.attributes[t.GEN_AI_USAGE_OUTPUT_TOKENS] == 5
    assert tuple(attempt.attributes[t.GEN_AI_RESPONSE_FINISH_REASONS]) == ("stop",)
    # The attempt is a child of the gateway span, in the same trace.
    assert attempt.parent is not None
    assert attempt.parent.span_id == spans[t.GATEWAY_SPAN][0].context.span_id


def test_failover_shows_the_failed_attempt_with_an_error_type() -> None:
    world = make_world()
    world.provider_a.set_outage(True)
    world.chat("kitchen")
    spans = spans_by_name(world)
    failed = spans["chat m-main"][0]
    assert failed.attributes[t.ERROR_TYPE] == "unavailable"
    assert failed.status.is_ok is False
    assert spans["chat m-main-b"][0].attributes[t.GEN_AI_PROVIDER_NAME] == "mock-b"
    gateway = spans[t.GATEWAY_SPAN][0].attributes
    assert gateway[t.AIP_ROUTE_FAILOVER] is True
    assert gateway[t.AIP_ROUTE_ATTEMPTS] == 2


def test_refusals_and_failures_are_recorded_with_their_status() -> None:
    world = make_world(tenant_overrides={"kitchen": {"requests_per_minute": 1}})
    world.chat("kitchen")
    world.chat("kitchen")  # 429
    world.provider_a.set_outage(True)
    world.provider_b.set_outage(True)
    world.chat("desk")  # 503
    gateway = [span for span in world.exporter.get_finished_spans() if span.name == t.GATEWAY_SPAN]
    assert [span.attributes[t.AIP_HTTP_STATUS] for span in gateway] == [200, 429, 503]
    assert gateway[1].attributes[t.ERROR_TYPE] == "rate_limited"
    assert gateway[1].status.is_ok is True  # a refusal is the gateway working, not a failure
    assert gateway[2].attributes[t.ERROR_TYPE] == "no_provider_available"
    assert gateway[2].status.is_ok is False


def test_a_cache_hit_has_no_provider_span() -> None:
    world = make_world()
    world.chat("kitchen", cache="exact")
    world.exporter.clear()
    world.chat("kitchen", cache="exact")
    spans = spans_by_name(world)
    assert set(spans) == {t.GATEWAY_SPAN}
    assert spans[t.GATEWAY_SPAN][0].attributes[t.AIP_CACHE_STATUS] == "hit_exact"


def test_spans_never_carry_prompt_text_answers_or_key_material() -> None:
    world = make_world()
    secret_question = "Guest Priya Raman in room 412 asks about her spa refund"
    world.chat("kitchen", text=secret_question, cache="exact")
    world.chat("kitchen", text=secret_question, cache="exact")
    world.provider_a.set_outage(True)
    world.chat("desk", text=secret_question)

    key = world.keys["kitchen"]
    forbidden = [secret_question, "Priya", "spa refund", SYSTEM_PROMPT, "echo:", key, hash_key(key)]
    spans = world.exporter.get_finished_spans()
    assert len(spans) >= 5
    for span in spans:
        haystack = " ".join(
            [span.name, str(dict(span.attributes or {})), str([event.name for event in span.events])]
            + [str(dict(event.attributes or {})) for event in span.events]
        )
        for text in forbidden:
            assert text not in haystack, f"{text!r} leaked into span {span.name}"


def test_the_default_tracer_is_a_safe_no_op() -> None:
    assert t.get_tracer(None) is not None
    assert t.attempt_span_name("m-main") == "chat m-main"
