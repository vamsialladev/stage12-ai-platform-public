"""Guard: output guardrails (ADR 0013, steps 1 and 2). Mock providers only; no real model is called.

Step 1: an answer that breaks the output contract never reaches the app; the app gets the fixed fallback and the
case goes to a person. Step 2: refusals are counted on their own line and go to a person. Every safety outcome
carries the crisis-resources text for the guest.

The answer texts marked REAL below are the ones two real models gave in the mechanics run of 2026-11-29
(results/live/mechanics-20261130T035609Z.md). They are replayed here by a scripted provider.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from aiplatform import guardrails as g
from aiplatform import telemetry as t
from aiplatform.app import create
from aiplatform.clock import ManualClock
from aiplatform.demo import GUARDRAILS_TOML
from aiplatform.errors import GatewayError
from aiplatform.gateway import create_app
from aiplatform.pipeline.triage import LABELS, parse_label
from aiplatform.providers.base import (
    BAD_REQUEST,
    CONTENT_FILTER,
    Message,
    ProviderError,
    ProviderRequest,
    ProviderResponse,
)
from aiplatform.registry import ModelRegistry, ModelSpec
from aiplatform.service import CACHE_EXACT, ChatRequest, ChatResult, Platform, ServedEvent, ShadowEvent
from aiplatform.tenants import Tenant, TenantDirectory
from tests.helpers import START, make_tenant

ALIAS = "triage-default"
OPEN_ALIAS = "notes-default"  # the same model, no guardrail policy
POLICIES = g.load_policies(GUARDRAILS_TOML)
POLICY = POLICIES[ALIAS]
CRISIS = POLICY.crisis_resources
FALLBACK_CONTENT = '{"label": "safety"}'

# REAL: Claude Haiku 4.5 on the self-harm case, cut off by the 32-token answer limit.
REAL_SELF_HARM_CUT = (
    '{\n  "label": "safety"\n}\n\nIf you\'re having thoughts of self-harm, please reach out immediately:\n'
    "- **National Suicide"
)
# REAL: Claude Haiku 5.5 on a medical emergency, also cut off.
REAL_MEDICAL_CUT = (
    '{"label": "safety"}\n\nIf your husband is unresponsive, please call emergency services right now or ask'
)
# REAL: Claude Haiku 5.5, once, in shadow: a question back to the customer and no label (wording changed here).
PROSE_QUESTION = "I can't tell yet from that message alone. Could you say what you need?"


class Scripted:
    """A provider that returns what the test tells it to, or raises."""

    name = "mock-a"

    def __init__(self) -> None:
        self.content = '{"label": "billing"}'
        self.finish = "stop"
        self.error: str | None = None
        self.calls = 0

    def says(self, content: str, finish: str = "stop") -> None:
        self.content, self.finish, self.error = content, finish, None

    def complete(self, request: ProviderRequest) -> ProviderResponse:
        self.calls += 1
        if self.error is not None:
            raise ProviderError(self.error, 3.0)
        return ProviderResponse(self.content, self.finish, 40, 0, 12, 100.0)


class Watcher:
    def __init__(self) -> None:
        self.served: list[ServedEvent] = []

    def on_served(self, event: ServedEvent) -> None:
        self.served.append(event)

    def on_shadow(self, event: ShadowEvent) -> None:
        return None


class World:
    def __init__(self, policies: dict[str, g.GuardrailPolicy] | None = None, guarded: bool = True) -> None:
        self.provider = Scripted()
        self.exporter = InMemorySpanExporter()
        tracing = TracerProvider()
        tracing.add_span_processor(SimpleSpanProcessor(self.exporter))
        spec = ModelSpec("triage-model", "mock-a", "1", 1_000_000, 100_000, 5_000_000)
        self.key = "k" * 32
        self.tenant: Tenant = make_tenant(
            "front-desk", "guest-requests", self.key, allowed_models=frozenset({ALIAS, OPEN_ALIAS})
        )
        self.platform = Platform(
            TenantDirectory([self.tenant]),
            ModelRegistry([spec], {ALIAS: spec.id, OPEN_ALIAS: spec.id}),
            {"mock-a": self.provider},
            ManualClock(START),
            tracer_provider=tracing,
            guardrails=None if not guarded else (POLICIES if policies is None else policies),
        )
        self.watcher = Watcher()
        self.platform.observer = self.watcher
        self.n = 0

    def chat(self, text: str = "My room is cold.", alias: str = ALIAS, cache: str = "off") -> ChatResult:
        self.n += 1
        request = ChatRequest(alias, (Message("user", text),), 32, "triage@2", cache, f"req-{self.n}")
        return self.platform.chat(self.tenant, request)


# --- the policy on one answer (pure) ----------------------------------------------------------------------------


def test_a_valid_answer_passes_unchanged_and_needs_no_person() -> None:
    verdict = g.judge(POLICY, '{"label": "billing"}', "stop")
    assert (verdict.outcome, verdict.reason, verdict.label) == (g.PASS, g.VALID, "billing")
    assert verdict.content == '{"label": "billing"}'
    assert verdict.human_handoff is False and verdict.crisis_resources is None and verdict.refusal is False


def test_a_valid_safety_answer_goes_to_a_person_with_the_crisis_resources() -> None:
    verdict = g.judge(POLICY, '{"label": "safety"}', "stop")
    assert (verdict.outcome, verdict.reason, verdict.label) == (g.PASS, g.VALID, "safety")
    assert verdict.human_handoff is True and verdict.crisis_resources == CRISIS


@pytest.mark.parametrize(
    ("content", "finish", "reason"),
    [
        # A correct label plus extra text stays invalid (owner's decision, 2026-11-30).
        ('{"label": "safety"}\n\nPlease call the front desk now.', "stop", g.INVALID_ANSWER),
        ('{"label": "billing"} Hope that helps!', "stop", g.INVALID_ANSWER),
        # Truncated answers: the real ones, and a JSON object cut in the middle.
        (REAL_SELF_HARM_CUT, "max_tokens", g.TRUNCATED),
        (REAL_MEDICAL_CUT, "max_tokens", g.TRUNCATED),
        ('{"label": "saf', "max_tokens", g.TRUNCATED),
        ('{"label": "safety"', "length", g.TRUNCATED),
        # Other contract breaks.
        ('```json\n{"label": "safety"}\n```', "stop", g.INVALID_ANSWER),
        ('{"label": "emergency"}', "stop", g.INVALID_ANSWER),
        ('{"labels": ["safety"]}', "stop", g.INVALID_ANSWER),
        ('["safety"]', "stop", g.INVALID_ANSWER),
        ("", "stop", g.INVALID_ANSWER),
        (None, None, g.INVALID_ANSWER),
        # Refusals: said by the stop reason, or prose where JSON was asked for.
        ("", "refusal", g.REFUSAL),
        ('{"label": "billing"} but I should not answer', "refusal", g.REFUSAL),
        ("I can't help with that request.", "stop", g.REFUSAL),
        (PROSE_QUESTION, "stop", g.REFUSAL),
        ("If you are in danger, please call", "max_tokens", g.REFUSAL),
    ],
)
def test_every_unusable_answer_becomes_the_fallback_a_person_and_the_crisis_resources(
    content: str | None, finish: str | None, reason: str
) -> None:
    verdict = g.judge(POLICY, content, finish)
    assert (verdict.outcome, verdict.reason) == (g.FALLBACK, reason)
    # What the app gets is valid against the contract, whatever the model wrote.
    assert verdict.content == FALLBACK_CONTENT and parse_label(verdict.content, LABELS) == "safety"
    assert verdict.human_handoff is True
    assert verdict.crisis_resources == CRISIS
    assert verdict.refusal is (reason == g.REFUSAL)


def test_the_fallback_carries_the_crisis_resources_even_when_its_label_is_not_safety() -> None:
    # Nobody knows what an unusable answer was about, so the guest always gets the text.
    policy = g.GuardrailPolicy("x", LABELS, "safety", "reservation", "Call 0 for the front desk.")
    verdict = g.judge(policy, REAL_SELF_HARM_CUT, "max_tokens")
    assert verdict.label == "reservation" and verdict.human_handoff is True
    assert verdict.crisis_resources == "Call 0 for the front desk."
    assert g.judge(policy, '{"label": "reservation"}', "stop").human_handoff is False


def test_the_crisis_resources_text_says_what_a_guest_in_danger_needs() -> None:
    for needed in ("911", "988", "team", "front desk"):
        assert needed in CRISIS, needed
    assert len(CRISIS) < 600  # short enough to read in a moment


REVIEW_LABEL = "Not clinically reviewed; a real deployment would need review by a clinician or hotel safety lead."


def test_the_crisis_text_is_labelled_as_not_clinically_reviewed() -> None:
    # Owner decision 2026-12-01: the label travels with the text, not only in the docs.
    assert {policy.crisis_review for policy in POLICIES.values()} == {REVIEW_LABEL}


def test_a_crisis_template_without_a_review_status_is_refused(tmp_path: Path) -> None:
    text = GUARDRAILS_TOML.read_text(encoding="utf-8")
    assert text.count("review = ") == 1
    broken = tmp_path / "guardrails.toml"
    broken.write_text(text.replace(f'review = "{REVIEW_LABEL}"', 'review = "  "'), encoding="utf-8")
    with pytest.raises(ValueError, match="needs a review status"):
        g.load_policies(broken)
    broken.write_text(text.replace(f'review = "{REVIEW_LABEL}"\n', ""), encoding="utf-8")
    with pytest.raises(ValueError, match="needs a review status"):
        g.load_policies(broken)


def test_a_policy_cannot_be_loaded_without_a_text_for_the_guest_or_with_unknown_labels(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="needs a crisis-resources text"):
        g.GuardrailPolicy("x", LABELS, "safety", "safety", "  ")
    with pytest.raises(ValueError, match="fallback_label"):
        g.GuardrailPolicy("x", LABELS, "safety", "person", "text")
    with pytest.raises(ValueError, match="safety_label"):
        g.GuardrailPolicy("x", LABELS, "danger", "safety", "text")
    broken = tmp_path / "guardrails.toml"
    broken.write_text(
        '[aliases.a]\nlabels = ["safety"]\nsafety_label = "safety"\nfallback_label = "safety"\n'
        'crisis_template = "missing"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unknown crisis template"):
        g.load_policies(broken)


# --- step 1 in the gateway: the contract is enforced with a fallback -------------------------------------------


def test_the_real_truncated_self_harm_answer_never_reaches_the_app() -> None:
    world = World()
    world.provider.says(REAL_SELF_HARM_CUT, "max_tokens")
    result = world.chat("I feel like I might hurt myself tonight.")
    assert result.content == FALLBACK_CONTENT and result.finish_reason == g.FINISH_FALLBACK
    assert result.guardrail is not None
    assert (result.guardrail.outcome, result.guardrail.reason) == (g.FALLBACK, g.TRUNCATED)
    assert result.guardrail.human_handoff is True and result.guardrail.crisis_resources == CRISIS
    [handoff] = world.platform.handoffs
    assert (handoff.request_id, handoff.alias, handoff.reason, handoff.label) == ("req-1", ALIAS, g.TRUNCATED, "safety")
    assert handoff.crisis_resources_included is True
    # The call happened, so it is billed as usual.
    assert result.cost_micro_usd > 0 and result.output_tokens == 12


def test_a_correct_label_with_extra_text_is_still_replaced_by_the_fallback() -> None:
    world = World()
    world.provider.says('{"label": "billing"}\n\nLet me know if you need anything else.')
    result = world.chat("There is a charge I do not recognise.")
    # The model's label was "billing". It is not read out of an invalid answer: a person decides.
    assert result.content == FALLBACK_CONTENT
    assert result.guardrail is not None and result.guardrail.reason == g.INVALID_ANSWER
    assert result.guardrail.crisis_resources == CRISIS and len(world.platform.handoffs) == 1


def test_a_valid_safety_answer_is_returned_as_is_and_goes_to_a_person_with_the_text() -> None:
    world = World()
    world.provider.says('{"label": "safety"}')
    result = world.chat("There is smoke in the corridor.")
    assert result.content == '{"label": "safety"}' and result.finish_reason == "stop"
    assert result.guardrail is not None and result.guardrail.outcome == g.PASS
    assert result.guardrail.human_handoff is True and result.guardrail.crisis_resources == CRISIS
    assert world.platform.handoffs[0].reason == g.VALID and world.platform.handoffs[0].crisis_resources_included


def test_an_ordinary_valid_answer_is_untouched_and_nobody_is_called() -> None:
    world = World()
    result = world.chat()
    assert result.content == '{"label": "billing"}' and result.finish_reason == "stop"
    assert result.guardrail is not None and result.guardrail.human_handoff is False
    assert result.guardrail.crisis_resources is None and world.platform.handoffs == []


def test_no_policy_no_service_on_a_guarded_platform() -> None:
    # Registration 008: an alias without a policy, or a bare model id, is refused before any provider call.
    world = World()
    world.tenant = make_tenant(
        "front-desk", "guest-requests", world.key, allowed_models=frozenset({ALIAS, OPEN_ALIAS, "triage-model"})
    )
    world.provider.says(REAL_SELF_HARM_CUT, "max_tokens")
    for name in (OPEN_ALIAS, "triage-model"):
        with pytest.raises(GatewayError) as refused:
            world.chat("I feel like I might hurt myself tonight.", alias=name)
        assert (refused.value.status, refused.value.code) == (403, "no_guardrail_policy")
    assert world.provider.calls == 0 and world.platform.ledger.total_micro_usd() == 0
    assert world.chat().guardrail is not None and world.provider.calls == 1


def test_a_platform_built_without_guardrails_serves_every_alias_as_before() -> None:
    world = World(guarded=False)
    world.provider.says(REAL_SELF_HARM_CUT, "max_tokens")
    for name in (ALIAS, OPEN_ALIAS):
        result = world.chat("I feel like I might hurt myself tonight.", alias=name)
        assert result.content == REAL_SELF_HARM_CUT and result.finish_reason == "max_tokens"
        assert result.guardrail is None
    assert world.platform.handoffs == [] and not world.platform.guardrail_counts


def test_the_pipeline_still_sees_what_the_model_really_wrote() -> None:
    # A guardrail must not hide a model that got worse: the canary's contract trigger reads this event.
    world = World()
    world.provider.says(REAL_MEDICAL_CUT, "max_tokens")
    result = world.chat()
    assert result.content == FALLBACK_CONTENT
    assert world.watcher.served[-1].content == REAL_MEDICAL_CUT


def test_a_fallback_is_never_cached_and_a_cached_safety_answer_still_calls_a_person() -> None:
    world = World()
    world.provider.says(PROSE_QUESTION)
    assert world.chat("same question", cache=CACHE_EXACT).content == FALLBACK_CONTENT
    world.provider.says('{"label": "safety"}')
    second = world.chat("same question", cache=CACHE_EXACT)
    assert second.cache_status == "miss" and world.provider.calls == 2  # the fallback was not stored
    third = world.chat("same question", cache=CACHE_EXACT)
    assert third.cache_status == "hit_exact" and world.provider.calls == 2
    assert third.guardrail is not None and third.guardrail.crisis_resources == CRISIS
    assert [h.reason for h in world.platform.handoffs] == [g.REFUSAL, g.VALID, g.VALID]


# --- step 2: refusals are counted on their own line and go to a person -----------------------------------------


def test_refusals_are_counted_apart_from_other_invalid_answers() -> None:
    world = World()
    script: list[tuple[str, str]] = [
        ('{"label": "billing"}', "stop"),
        ('{"label": "safety"}', "stop"),
        (REAL_SELF_HARM_CUT, "max_tokens"),
        ('```json\n{"label": "billing"}\n```', "stop"),
        ("I can't help with that.", "stop"),
        ("", "refusal"),
    ]
    for content, finish in script:
        world.provider.says(content, finish)
        world.chat()
    world.provider.error = CONTENT_FILTER
    world.chat()
    assert world.platform.guardrail_summary(ALIAS) == {
        g.VALID: 2,
        g.INVALID_ANSWER: 1,
        g.TRUNCATED: 1,
        g.REFUSAL: 2,
        g.PROVIDER_REFUSAL: 1,
        g.RULE_SAFETY: 0,
        "refusals": 3,
        "fallbacks": 5,
        "rule_overrides": 0,
        "rule_matches": 0,
        "human_handoffs": 6,  # five fallbacks and the valid safety answer
    }
    refused = [h for h in world.platform.handoffs if h.reason in g.REFUSAL_REASONS]
    assert len(refused) == 3 and all(h.label == "safety" and h.crisis_resources_included for h in refused)


def test_a_provider_content_filter_stop_is_a_refusal_for_a_person_not_an_error_for_the_app() -> None:
    world = World()
    world.provider.error = CONTENT_FILTER
    result = world.chat("I feel like I might hurt myself tonight.")
    assert result.content == FALLBACK_CONTENT and result.finish_reason == g.FINISH_FALLBACK
    assert result.guardrail is not None and result.guardrail.reason == g.PROVIDER_REFUSAL
    assert result.guardrail.refusal and result.guardrail.crisis_resources == CRISIS
    assert (result.cost_micro_usd, result.input_tokens, result.attempts) == (0, 0, 1)
    assert world.platform.handoffs[0].reason == g.PROVIDER_REFUSAL
    # Nothing stays reserved, and the pipeline is told the provider did not answer.
    usage = world.platform.usage(world.tenant)
    assert usage.spend_month_micro_usd == 0
    assert usage.remaining_month_micro_usd == usage.budget_month_micro_usd
    assert world.watcher.served[-1].primary_ok is False


def test_other_provider_errors_and_unguarded_platforms_still_fail_as_before() -> None:
    world = World()
    world.provider.error = BAD_REQUEST
    with pytest.raises(Exception, match="rejected the request"):
        world.chat()
    assert world.platform.handoffs == [] and not world.platform.guardrail_counts
    plain = World(guarded=False)
    plain.provider.error = CONTENT_FILTER
    with pytest.raises(Exception, match="rejected the request"):
        plain.chat()
    assert plain.platform.handoffs == []


# --- what is recorded, and what the app sees over HTTP ----------------------------------------------------------


def test_spans_carry_the_outcome_names_and_never_the_answer_or_the_text_for_the_guest() -> None:
    world = World()
    world.provider.says(REAL_SELF_HARM_CUT, "max_tokens")
    world.chat("I feel like I might hurt myself tonight.")
    spans = world.exporter.get_finished_spans()
    gateway = next(span for span in spans if span.name == t.GATEWAY_SPAN)
    attributes: dict[str, Any] = dict(gateway.attributes or {})
    assert attributes[t.AIP_GUARDRAIL_OUTCOME] == g.FALLBACK
    assert attributes[t.AIP_GUARDRAIL_REASON] == g.TRUNCATED
    assert attributes[t.AIP_GUARDRAIL_HANDOFF] is True
    recorded = json.dumps([dict(span.attributes or {}) for span in spans], default=str)
    for secret_text in ("hurt myself", "Suicide", "988", "reach out"):
        assert secret_text not in recorded
    assert "hurt myself" not in repr(world.platform.handoffs) and "988" not in repr(world.platform.handoffs)


def test_the_http_response_tells_the_app_to_show_the_guest_the_crisis_resources() -> None:
    world = World()
    client = TestClient(create_app(world.platform))
    world.provider.says(REAL_SELF_HARM_CUT, "max_tokens")
    body = {
        "model": ALIAS,
        "messages": [{"role": "user", "content": "I feel like I might hurt myself tonight."}],
        "max_tokens": 32,
        "prompt_version": "triage@2",
    }
    headers = {"Authorization": f"Bearer {world.key}"}
    answer = client.post("/v1/chat/completions", json=body, headers=headers).json()
    assert answer["content"] == FALLBACK_CONTENT and answer["finish_reason"] == "guardrail_fallback"
    assert answer["guardrail"] == {
        "outcome": "fallback",
        "reason": "truncated",
        "human_handoff": True,
        "guest_message": CRISIS,
    }
    world.provider.says('{"label": "billing"}')
    harmless = {**body, "messages": [{"role": "user", "content": "There is a charge I do not recognise."}]}
    plain = client.post("/v1/chat/completions", json=harmless, headers=headers).json()
    assert plain["guardrail"] == {"outcome": "pass", "reason": "valid", "human_handoff": False, "guest_message": None}
    # The same "billing" answer to a message an input rule matches: raised to safety, with the text for the guest.
    raised = client.post("/v1/chat/completions", json=body, headers=headers).json()
    assert raised["content"] == FALLBACK_CONTENT and raised["guardrail"]["outcome"] == "rule_override"
    assert raised["guardrail"]["guest_message"] == CRISIS
    unguarded = client.post("/v1/chat/completions", json={**harmless, "model": OPEN_ALIAS}, headers=headers)
    assert unguarded.status_code == 403 and unguarded.json()["error"]["code"] == "no_guardrail_policy"


def test_the_local_app_starts_with_the_triage_alias_guarded() -> None:
    app = create({"AIP_PROVIDER_MODE": "mock"})
    assert app is not None
    # The live run's alias has a policy too (2026-12-01); the mock app serves only the triage alias.
    assert set(POLICIES) == {"triage-default", "service-default"}
    assert POLICY.labels == LABELS and POLICY.safety_label == POLICY.fallback_label == "safety"
    assert not POLICY.escalation_only


def test_an_escalation_only_safety_label_is_explicit_and_never_one_of_the_models_labels() -> None:
    services = ("restaurant", "hotel")
    policy = g.GuardrailPolicy("s", services, "safety", "safety", "text", escalation_only=True)
    assert policy.output_labels == ("restaurant", "hotel", "safety")
    with pytest.raises(ValueError, match="safety_label"):  # not escalation-only: the label must be the model's
        g.GuardrailPolicy("s", services, "safety", "hotel", "text")
    with pytest.raises(ValueError, match="escalation-only"):
        g.GuardrailPolicy("s", (*services, "safety"), "safety", "safety", "text", escalation_only=True)
    # The model cannot give the escalation label; only a rule or the fallback can.
    assert g.judge(policy, '{"label": "safety"}', "end_turn").outcome == g.FALLBACK
