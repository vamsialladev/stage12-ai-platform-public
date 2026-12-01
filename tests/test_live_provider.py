"""The live provider adapter and live mode, driven by a fake client. No test here touches the network."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import pytest

from aiplatform import live
from aiplatform.clock import SystemClock
from aiplatform.providers import base
from aiplatform.providers.anthropic_live import MODEL_OPTIONS, AnthropicProvider, error_kind
from aiplatform.providers.base import Message, ProviderError, ProviderRequest
from aiplatform.tokens import count_all, upper_bound_all
from scripts import live_smoke

FAKE_KEY = "sk-ant-" + "x" * 30  # shape only; not a credential
LIVE_ENV = {live.MODE: "live", live.CAP: "0.25", live.KEY: FAKE_KEY}


class FakeMessages:
    def __init__(self, text: str = '{"label": "housekeeping"}', raises: Exception | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._text = text
        self._raises = raises

    def create(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self._raises is not None:
            raise self._raises
        # The service task has its own labels; every other prompt gets the configured text.
        text = '{"label": "hotel"}' if "exactly one service" in str(kwargs.get("system", "")) else self._text
        # Like the real API: after an answer prefill, only the continuation comes back.
        last = kwargs["messages"][-1]
        if last["role"] == "assistant" and text.startswith(last["content"]):
            text = text[len(last["content"]) :]
        return SimpleNamespace(
            content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
            stop_reason="end_turn",
            usage=SimpleNamespace(
                input_tokens=70, output_tokens=9, cache_read_input_tokens=20, cache_creation_input_tokens=None
            ),
        )


class FakeClient:
    def __init__(self, messages: FakeMessages | None = None) -> None:
        self.messages = messages or FakeMessages()


def sdk_error(cls: type[Exception], status: int | None = None) -> Exception:
    """An SDK exception without a real HTTP response behind it."""
    exc = cls.__new__(cls)
    if status is not None:
        exc.status_code = status  # type: ignore[attr-defined]
    return exc


def request(model: str = "claude-haiku-5-5") -> ProviderRequest:
    return ProviderRequest(model, (Message("system", "Classify."), Message("user", "Towels please")), 16, "t:1")


def test_request_shape_and_usage_mapping() -> None:
    client = FakeClient()
    response = AnthropicProvider(client).complete(request())

    sent = client.messages.calls[0]
    assert sent["model"] == "claude-haiku-5-5"
    assert sent["max_tokens"] == 16
    assert sent["system"] == "Classify."
    assert sent["messages"] == [{"role": "user", "content": "Towels please"}]
    assert sent["thinking"] == {"type": "disabled"}
    assert "temperature" not in sent
    assert response.content == '{"label": "housekeeping"}'
    assert response.finish_reason == "end_turn"
    assert (response.input_tokens, response.cached_input_tokens, response.output_tokens) == (90, 20, 9)
    assert response.latency_ms >= 0


def test_the_older_model_gets_no_thinking_or_effort_fields() -> None:
    client = FakeClient()
    AnthropicProvider(client).complete(request("claude-haiku-4-5"))
    assert "thinking" not in client.messages.calls[0]
    assert "output_config" not in client.messages.calls[0]


def test_the_older_model_gets_an_answer_prefill_and_the_caller_gets_the_whole_answer() -> None:
    # Registration 005: Claude Haiku 4.5 wrapped its JSON in a code fence; its answer now starts with "{".
    client = FakeClient()
    response = AnthropicProvider(client).complete(request("claude-haiku-4-5"))
    assert client.messages.calls[0]["messages"] == [
        {"role": "user", "content": "Towels please"},
        {"role": "assistant", "content": "{"},
    ]
    assert response.content == '{"label": "housekeeping"}'
    # The newer model rejects a prefill, so it never gets one.
    AnthropicProvider(client).complete(request("claude-haiku-5-5"))
    assert client.messages.calls[1]["messages"] == [{"role": "user", "content": "Towels please"}]
    # Without the option the request is as before.
    AnthropicProvider(client, prefill={}).complete(request("claude-haiku-4-5"))
    assert client.messages.calls[2]["messages"] == [{"role": "user", "content": "Towels please"}]


def test_an_unknown_model_never_reaches_the_client() -> None:
    client = FakeClient()
    with pytest.raises(ProviderError) as caught:
        AnthropicProvider(client).complete(request("some-other-model"))
    assert caught.value.kind == base.BAD_REQUEST
    assert client.messages.calls == []


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (sdk_error(anthropic.APITimeoutError), base.TIMEOUT),
        (sdk_error(anthropic.APIConnectionError), base.UNAVAILABLE),
        (sdk_error(anthropic.RateLimitError, 429), base.RATE_LIMITED),
        (sdk_error(anthropic.AuthenticationError, 401), base.AUTH),
        (sdk_error(anthropic.PermissionDeniedError, 403), base.AUTH),
        (sdk_error(anthropic.APIStatusError, 529), base.UNAVAILABLE),
        (sdk_error(anthropic.APIStatusError, 408), base.TIMEOUT),
        (sdk_error(anthropic.InternalServerError, 500), base.SERVER_ERROR),
        (sdk_error(anthropic.BadRequestError, 400), base.BAD_REQUEST),
        (sdk_error(anthropic.NotFoundError, 404), base.BAD_REQUEST),
    ],
)
def test_sdk_errors_map_to_gateway_failure_kinds(exc: Exception, kind: str) -> None:
    assert error_kind(exc) == kind
    client = FakeClient(FakeMessages(raises=exc))
    with pytest.raises(ProviderError) as caught:
        AnthropicProvider(client).complete(request())
    assert caught.value.kind == kind


def test_every_live_registry_model_has_request_options() -> None:
    registry = live.load_registry(live.LIVE_MODELS_TOML)
    assert {spec.id for spec in registry.models()} == set(MODEL_OPTIONS) == set(live_smoke.MODELS)


def test_the_live_token_bound_is_never_below_the_word_count() -> None:
    texts = ["Classify the hotel request.", "The tap in 204 is dripping, por favor: ¿pueden venir?", ""]
    assert upper_bound_all(texts) >= sum(len(t.encode("utf-8")) for t in texts) > count_all(texts)


# --- settings and preflight ----------------------------------------------------------------------------------


def test_env_file_parsing_and_environment_wins(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text('# comment\nAIP_PROVIDER_MODE=mock\nAIP_SPEND_CAP_USD="0.25"\n\nnot a line\n', encoding="utf-8")
    merged = live.settings({"AIP_PROVIDER_MODE": "live", "EMPTY": ""}, env_file)
    assert merged == {"AIP_PROVIDER_MODE": "live", "AIP_SPEND_CAP_USD": "0.25"}
    assert live.settings({}, tmp_path / "absent") == {}


def test_preflight_reports_status_and_never_a_value() -> None:
    assert live.ready(live.preflight(LIVE_ENV))
    assert FAKE_KEY not in live.render(live.preflight(LIVE_ENV))

    statuses = {f.name: f.status for f in live.preflight({})}
    assert statuses == {live.MODE: live.MISSING, live.CAP: live.MISSING, live.KEY: live.MISSING}

    bad = {live.MODE: "mock", live.CAP: "0", live.KEY: "not-a-key-value"}
    findings = live.preflight(bad)
    assert {f.name: f.status for f in findings} == {
        live.MODE: live.INVALID,
        live.CAP: live.INVALID,
        live.KEY: live.INVALID,
    }
    assert "not-a-key-value" not in live.render(findings)
    assert not live.ready(findings)


def test_live_platform_refuses_without_a_cap_or_a_key() -> None:
    with pytest.raises(ValueError, match="no spend without a cap"):
        live.build_live_platform({live.MODE: "live", live.KEY: FAKE_KEY}, SystemClock(), FakeClient())
    with pytest.raises(RuntimeError, match="preflight failed"):
        live.build_live_platform({live.MODE: "live", live.CAP: "0.25"}, SystemClock())


def test_live_platform_reserves_with_the_high_token_bound_and_carries_the_cap() -> None:
    platform = live.build_live_platform(LIVE_ENV, SystemClock(), FakeClient())
    text = ["Classify the hotel request.", "Towels please"]
    assert platform.estimate_tokens(text) == upper_bound_all(text) > count_all(text)
    assert platform.quota.platform_can_spend(250_000)
    assert not platform.quota.platform_can_spend(250_001)


# --- the smoke test's own logic, with a fake client ----------------------------------------------------------


def test_smoke_run_with_a_fake_client_passes_and_accounts_for_every_call() -> None:
    client = FakeClient()
    report = live_smoke.run(LIVE_ENV, client)

    assert len(client.messages.calls) == 30
    assert report["clean_pass"] is True
    assert [m["calls"] for m in report["models"]] == [15, 15]
    assert 0 < report["spend_micro_usd"] <= report["cap_micro_usd"]
    assert report["spend_micro_usd"] == sum(m["micro_usd"] for m in report["models"])
    rows = report["models"][0]["rows"]
    assert len({row["category"] for row in rows}) == 7  # six triage categories and the service messages
    assert [row["prompt"] for row in rows] == ["triage@2"] * 10 + ["service@1"] * 5
    # The real-model prompts are the ones sent: no code fences, and room for the answer.
    systems = {call["system"] for call in client.messages.calls}
    assert len(systems) == 2 and all("no code fences" in system for system in systems)
    assert {call["max_tokens"] for call in client.messages.calls} == {32}
    # Each answer's text and shape are kept, so a failed run explains itself.
    assert rows[0]["answer"] == '{"label": "housekeeping"}' and report["models"][0]["shapes"] == {"json": 15}
    assert "YES" in live_smoke.render(report) and "json 15" in live_smoke.render(report)


def test_a_fenced_answer_fails_the_smoke_test_and_is_named() -> None:
    # What the first real run most likely met: valid JSON wrapped in a code fence is not a valid answer.
    client = FakeClient(FakeMessages(text='```json\n{"label": "housekeeping"}\n```'))
    report = live_smoke.run(LIVE_ENV, client)
    assert report["clean_pass"] is False
    assert report["checks"]["every_answer_valid"] is False
    # The model without a prefill returns the fence as it is.
    assert report["models"][1]["shapes"] == {"fenced": 10, "json": 5}


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (None, "none"),
        ('{"label": "billing"}', "json"),
        (' {"label": "billing"}\n', "json"),
        ('```json\n{"label": "billing"}\n```', "fenced"),
        ('```json\n{"label": "bil', "fenced_cut"),
        ('{"label": "bil', "json_cut"),
        ("The label is billing.", "prose"),
        ('"billing"', "other_json"),
    ],
)
def test_answer_shapes(content: str | None, expected: str) -> None:
    assert live_smoke.shape(content) == expected


def test_smoke_run_sends_nothing_once_the_cap_cannot_cover_a_call() -> None:
    client = FakeClient()
    report = live_smoke.run({**LIVE_ENV, live.CAP: "0.000001"}, client)

    assert client.messages.calls == []
    assert report["spend_micro_usd"] == 0
    assert report["clean_pass"] is False
    assert report["models"][0]["errors"] == {"platform_cap": 15}


def test_smoke_run_reports_provider_errors_as_not_clean() -> None:
    client = FakeClient(FakeMessages(raises=sdk_error(anthropic.RateLimitError, 429)))
    report = live_smoke.run(LIVE_ENV, client)
    assert report["clean_pass"] is False
    assert report["spend_micro_usd"] == 0
    assert report["models"][1]["errors"] == {base.RATE_LIMITED: 15}


def test_smoke_refuses_a_cap_above_the_milestone_cap() -> None:
    with pytest.raises(SystemExit, match="above this milestone's cap"):
        live_smoke.run({**LIVE_ENV, live.CAP: "3"}, FakeClient())


def test_smoke_main_stops_at_a_failed_preflight(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(live, "settings", lambda: {})
    assert live_smoke.main(["--out", str(tmp_path)]) == 2
    assert list(tmp_path.iterdir()) == []
