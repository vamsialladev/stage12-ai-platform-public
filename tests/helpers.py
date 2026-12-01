"""A small fixed world for the tests: two mock providers, a registry, four tenants, a platform and an HTTP client.

API keys are generated when the world is built. No key is written anywhere.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from aiplatform.clock import ManualClock, epoch
from aiplatform.gateway import create_app
from aiplatform.providers.mock import MockModel, MockProvider
from aiplatform.registry import DEPRECATED, ModelRegistry, ModelSpec
from aiplatform.service import Platform
from aiplatform.tenants import ROLE_ADMIN, Tenant, TenantDirectory, hash_key

START = epoch(2026, 11, 28, 12, 0, 0)
SYSTEM_PROMPT = "You are the hotel assistant. Answer briefly."


def echo(text: str) -> str:
    return f"echo: {text}"


def make_registry() -> ModelRegistry:
    def spec(model_id: str, provider: str, **extra: Any) -> ModelSpec:
        base: dict[str, Any] = {
            "version": "1",
            "input_price": 1_000_000,
            "cached_input_price": 100_000,
            "output_price": 5_000_000,
        }
        base.update(extra)
        return ModelSpec(id=model_id, provider=provider, **base)

    return ModelRegistry(
        [
            spec("m-main", "mock-a", fallbacks=("m-main-b",)),
            spec("m-main-b", "mock-b", input_price=2_000_000, cached_input_price=200_000, output_price=10_000_000),
            spec("m-solo", "mock-a"),
            spec("m-next", "mock-a", version="2"),
            spec(
                "m-old",
                "mock-a",
                status=DEPRECATED,
                deprecation_date=date(2026, 10, 1),
                retirement_date=date(2027, 1, 15),
            ),
            spec("m-gone", "mock-a", retirement_date=date(2026, 6, 30)),
            # In the registry, but mock-a does not serve it: the provider answers "bad request".
            spec("m-missing", "mock-a", fallbacks=("m-main-b",)),
        ],
        {"assist": "m-main"},
    )


def make_tenant(tenant_id: str, team: str, key: str, **extra: Any) -> Tenant:
    base: dict[str, Any] = {
        "requests_per_minute": 1000,
        "tokens_per_day": 1_000_000,
        "budget_month_micro_usd": 100_000_000,
        "allowed_models": frozenset({"assist", "m-main", "m-solo", "m-old", "m-gone", "m-missing"}),
        "allow_exact_cache": True,
        "allow_semantic_cache": True,
    }
    base.update(extra)
    return Tenant(id=tenant_id, team=team, key_hashes=(hash_key(key),), **base)


@dataclass
class World:
    clock: ManualClock
    registry: ModelRegistry
    provider_a: MockProvider
    provider_b: MockProvider
    keys: dict[str, str]
    tenants: TenantDirectory
    platform: Platform
    exporter: InMemorySpanExporter
    client: TestClient = field(init=False)

    def __post_init__(self) -> None:
        self.client = TestClient(create_app(self.platform))

    def auth(self, tenant_id: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.keys[tenant_id]}"}

    def tenant(self, tenant_id: str) -> Tenant:
        return self.tenants.get(tenant_id)

    def chat(
        self,
        tenant_id: str,
        text: str = "Where is the pool?",
        model: str = "assist",
        max_tokens: int = 50,
        prompt_version: str = "faq@1",
        cache: str | None = None,
        system: str | None = SYSTEM_PROMPT,
        request_id: str | None = None,
    ) -> Any:
        messages = [{"role": "user", "content": text}]
        if system is not None:
            messages.insert(0, {"role": "system", "content": system})
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "prompt_version": prompt_version,
        }
        if cache is not None:
            body["cache"] = {"mode": cache}
        if request_id is not None:
            body["request_id"] = request_id
        return self.client.post("/v1/chat/completions", json=body, headers=self.auth(tenant_id))

    def provider_calls(self) -> int:
        return self.provider_a.calls + self.provider_b.calls


def make_world(
    tenant_overrides: dict[str, dict[str, Any]] | None = None,
    platform_cap_micro_usd: int | None = None,
    rate_limit_a: int | None = None,
) -> World:
    clock = ManualClock(START)
    registry = make_registry()
    plain = MockModel(fn=echo, base_latency_ms=100.0, jitter_ms=0.0)
    served_by_a = {name: plain for name in ("m-main", "m-solo", "m-next", "m-old", "m-gone")}
    provider_a = MockProvider("mock-a", served_by_a, clock, seed=1, rate_limit_per_minute=rate_limit_a)
    provider_b = MockProvider("mock-b", {"m-main-b": plain}, clock, seed=2)
    keys = {name: secrets.token_urlsafe(24) for name in ("kitchen", "desk", "nobudget", "admin")}
    overrides = tenant_overrides or {}
    tenants = TenantDirectory(
        [
            make_tenant("kitchen", "knowledge", keys["kitchen"], **overrides.get("kitchen", {})),
            make_tenant("desk", "guest-requests", keys["desk"], **overrides.get("desk", {})),
            make_tenant("nobudget", "loyalty", keys["nobudget"], budget_month_micro_usd=None),
            make_tenant("admin", "platform", keys["admin"], role=ROLE_ADMIN, allowed_models=frozenset({"*"})),
        ]
    )
    exporter = InMemorySpanExporter()
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))
    platform = Platform(
        tenants,
        registry,
        {"mock-a": provider_a, "mock-b": provider_b},
        clock,
        tracer_provider=tracer_provider,
        platform_cap_micro_usd=platform_cap_micro_usd,
    )
    return World(clock, registry, provider_a, provider_b, keys, tenants, platform, exporter)
