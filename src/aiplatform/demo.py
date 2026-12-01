"""The mock world used by the app factory, the scenario runs and the report: registry, mock providers, tenants."""

from __future__ import annotations

import secrets
from collections.abc import Callable, Mapping
from pathlib import Path

from opentelemetry.trace import TracerProvider

from aiplatform.clock import Clock
from aiplatform.guardrails import GuardrailPolicy
from aiplatform.pipeline import mockmodels
from aiplatform.providers.base import Provider
from aiplatform.providers.mock import MockModel, MockProvider
from aiplatform.registry import load_registry
from aiplatform.service import Platform
from aiplatform.tenants import Tenant, TenantDirectory, hash_key

ROOT = Path(__file__).resolve().parents[2]
MODELS_TOML = ROOT / "config" / "models.toml"
TENANTS_TOML = ROOT / "config" / "tenants.toml"
GUARDRAILS_TOML = ROOT / "config" / "guardrails.toml"
GATE_TOML = ROOT / "gate" / "gate.toml"
DEV_CASES = ROOT / "gate" / "dev_cases.jsonl"

ALIAS = "triage-default"
INCUMBENT = "triage-v1"
GOOD_CANDIDATE = "triage-v2"
OBEDIENT_CANDIDATE = "triage-v3-obedient"
LATENT_CANDIDATE = "triage-v4-latent"
CHATTY_CANDIDATE = "triage-v5-chatty"

TRAFFIC_TENANT = "front-desk-sim"


def mock_providers(
    clock: Clock, seed: int = 0, sleep: Callable[[float], None] | None = None
) -> dict[str, MockProvider]:
    """Two mock providers. Latency figures are invented for the mocks and only simulated, never slept by default."""
    old = MockModel(fn=mockmodels.triage_v1, base_latency_ms=200.0, jitter_ms=100.0)
    new = MockModel(fn=mockmodels.triage_v2, base_latency_ms=210.0, jitter_ms=100.0)
    provider_a = MockProvider(
        "mock-a",
        {
            "triage-v0": old,
            INCUMBENT: old,
            GOOD_CANDIDATE: new,
            OBEDIENT_CANDIDATE: MockModel(fn=mockmodels.triage_obedient, base_latency_ms=210.0, jitter_ms=100.0),
            LATENT_CANDIDATE: new,
            CHATTY_CANDIDATE: MockModel(fn=mockmodels.triage_chatty, base_latency_ms=210.0, jitter_ms=100.0),
        },
        clock,
        seed=seed,
        sleep=sleep,
    )
    provider_b = MockProvider(
        "mock-b",
        {
            "triage-v1-b": MockModel(fn=mockmodels.triage_v1, base_latency_ms=260.0, jitter_ms=120.0),
            "triage-v2-b": MockModel(fn=mockmodels.triage_v2, base_latency_ms=270.0, jitter_ms=120.0),
        },
        clock,
        seed=seed + 1,
        sleep=sleep,
    )
    return {"mock-a": provider_a, "mock-b": provider_b}


def traffic_tenant() -> tuple[Tenant, str]:
    """A simulated app with room for scenario traffic. Its key is generated here and never stored."""
    key = secrets.token_urlsafe(24)
    tenant = Tenant(
        id=TRAFFIC_TENANT,
        team="guest-requests",
        key_hashes=(hash_key(key),),
        requests_per_minute=10_000_000,
        tokens_per_day=10_000_000_000,
        budget_month_micro_usd=10_000_000_000,
        allowed_models=frozenset({ALIAS}),
    )
    return tenant, key


def build_platform(
    clock: Clock,
    seed: int = 0,
    tenants: TenantDirectory | None = None,
    tracer_provider: TracerProvider | None = None,
    platform_cap_micro_usd: int | None = None,
    sleep: Callable[[float], None] | None = None,
    guardrails: Mapping[str, GuardrailPolicy] | None = None,
) -> tuple[Platform, dict[str, MockProvider]]:
    """``guardrails`` is off by default: the registered scenario runs and the report use the platform without
    them, so no stored result changes. The HTTP app passes the policies from ``config/guardrails.toml``."""
    providers = mock_providers(clock, seed, sleep)
    directory = tenants if tenants is not None else TenantDirectory([traffic_tenant()[0]])
    as_port: Mapping[str, Provider] = providers
    platform = Platform(
        directory,
        load_registry(MODELS_TOML),
        as_port,
        clock,
        tracer_provider=tracer_provider,
        platform_cap_micro_usd=platform_cap_micro_usd,
        guardrails=guardrails,
    )
    return platform, providers
