"""The mock provider: simulated latency, errors, rate limits, outages and prompt caching, all repeatable."""

from __future__ import annotations

import pytest

from aiplatform.clock import ManualClock, SystemClock, epoch, utc_date, utc_datetime
from aiplatform.providers.base import Message, ProviderError, ProviderRequest
from aiplatform.providers.mock import MockModel, MockProvider
from aiplatform.tenants import load_tenants
from tests.helpers import START, echo


def request(text: str = "hello there", max_tokens: int = 20, scope: str = "t", model: str = "m") -> ProviderRequest:
    return ProviderRequest(model, (Message("system", "Be brief."), Message("user", text)), max_tokens, scope)


def provider(model: MockModel, seed: int = 7, **extra: object) -> MockProvider:
    return MockProvider("mock", {"m": model}, ManualClock(START), seed=seed, **extra)  # type: ignore[arg-type]


def test_latency_is_simulated_within_bounds_and_repeatable_for_a_seed() -> None:
    model = MockModel(fn=echo, base_latency_ms=200.0, jitter_ms=100.0)
    first = [provider(model).complete(request()).latency_ms for _ in range(1)]
    one, two = provider(model, seed=3), provider(model, seed=3)
    run_one = [one.complete(request()).latency_ms for _ in range(50)]
    run_two = [two.complete(request()).latency_ms for _ in range(50)]
    assert run_one == run_two
    assert all(200.0 <= value <= 300.0 for value in run_one + first)
    assert len(set(run_one)) > 40


def test_latency_is_not_slept_unless_a_sleep_function_is_given() -> None:
    slept: list[float] = []
    model = MockModel(fn=echo, base_latency_ms=250.0, jitter_ms=0.0)
    provider(model, sleep=slept.append).complete(request())
    assert slept == [0.25]


def test_error_and_timeout_rates_are_simulated() -> None:
    flaky = provider(MockModel(fn=echo, error_rate=0.2, timeout_rate=0.1), seed=11)
    kinds: list[str] = []
    for _ in range(2000):
        try:
            flaky.complete(request())
            kinds.append("ok")
        except ProviderError as exc:
            kinds.append(exc.kind)
            assert exc.retryable
    assert 0.16 < kinds.count("server_error") / 2000 < 0.24
    assert 0.07 < kinds.count("timeout") / 2000 < 0.13
    assert flaky.calls == 2000


def test_rate_limit_resets_each_minute() -> None:
    clock = ManualClock(START)
    limited = MockProvider("mock", {"m": MockModel(fn=echo)}, clock, rate_limit_per_minute=2)
    limited.complete(request())
    limited.complete(request())
    with pytest.raises(ProviderError, match="rate_limited"):
        limited.complete(request())
    clock.advance(60)
    assert limited.complete(request()).finish_reason == "stop"


def test_outage_switch_and_unknown_model() -> None:
    mock = provider(MockModel(fn=echo))
    mock.set_outage(True)
    with pytest.raises(ProviderError, match="unavailable"):
        mock.complete(request())
    mock.set_outage(False)
    with pytest.raises(ProviderError, match="bad_request") as caught:
        mock.complete(request(model="nope"))
    assert caught.value.retryable is False


def test_usage_is_reported_and_long_answers_are_cut_at_max_tokens() -> None:
    mock = provider(MockModel(fn=lambda text: "one two three four five"))
    full = mock.complete(request(max_tokens=10))
    assert (full.content, full.finish_reason, full.output_tokens) == ("one two three four five", "stop", 5)
    assert full.input_tokens == 4  # "Be brief." + "hello there"
    cut = mock.complete(request(max_tokens=3))
    assert (cut.content, cut.finish_reason, cut.output_tokens) == ("one two three", "length", 3)


def test_prompt_cache_is_scoped_and_expires() -> None:
    clock = ManualClock(START)
    mock = MockProvider("mock", {"m": MockModel(fn=echo)}, clock)
    assert mock.complete(request(scope="tenant:a")).cached_input_tokens == 0
    assert mock.complete(request(scope="tenant:a", text="another question")).cached_input_tokens == 2
    assert mock.complete(request(scope="tenant:b")).cached_input_tokens == 0
    clock.advance(301)
    assert mock.complete(request(scope="tenant:a")).cached_input_tokens == 0
    no_system = ProviderRequest("m", (Message("user", "hi"),), 5, "tenant:a")
    assert mock.complete(no_system).cached_input_tokens == 0


def test_degrade_changes_a_model_at_run_time() -> None:
    mock = provider(MockModel(fn=echo, base_latency_ms=100.0, jitter_ms=0.0))
    assert mock.complete(request()).latency_ms == 100.0
    mock.degrade("m", latency_factor=3.0)
    assert mock.complete(request()).latency_ms == 300.0
    mock.degrade("m", error_rate=1.0)
    with pytest.raises(ProviderError, match="server_error"):
        mock.complete(request())


def test_clocks() -> None:
    clock = ManualClock(START)
    assert utc_date(clock).isoformat() == "2026-11-28"
    assert utc_datetime(clock).hour == 12
    with pytest.raises(ValueError, match="backwards"):
        clock.advance(-1)
    assert SystemClock().now() > epoch(2020, 1, 1)


def test_tenants_load_from_toml_with_keys_from_the_environment(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "tenants.toml"
    path.write_text(
        "\n".join(
            [
                "[tenants.front-desk]",
                'team = "guest-requests"',
                "requests_per_minute = 60",
                "tokens_per_day = 200000",
                "budget_month_micro_usd = 5000000",
                'allowed_models = ["assist"]',
                "allow_exact_cache = true",
                "[tenants.no-budget]",
                'team = "loyalty"',
                "requests_per_minute = 1",
                "tokens_per_day = 1",
            ]
        ),
        encoding="utf-8",
    )
    directory = load_tenants(path, {"AIP_KEY_FRONT_DESK": "a-test-key-made-up-here"})
    tenant = directory.authenticate("Bearer a-test-key-made-up-here")  # fake-secret
    assert (tenant.id, tenant.team, tenant.allow_exact_cache) == ("front-desk", "guest-requests", True)
    assert tenant.may_use("assist") and not tenant.may_use("m-main")
    assert directory.get("no-budget").budget_month_micro_usd is None
    assert directory.get("no-budget").key_hashes == ()
    assert len(directory.all()) == 2
