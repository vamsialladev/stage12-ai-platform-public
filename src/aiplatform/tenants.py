"""Tenants and authentication (ADR 0002).

A tenant is one app. Its record carries the team (for cost), the role, the allowed models, the quotas and the
cache permissions. Only SHA-256 hashes of API keys are stored.
"""

from __future__ import annotations

import hashlib
import hmac
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from aiplatform.errors import GatewayError, unauthenticated

ROLE_APP = "app"
ROLE_ADMIN = "platform-admin"
ANY_MODEL = "*"
BEARER = "Bearer "


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Tenant:
    id: str
    team: str
    key_hashes: tuple[str, ...]
    requests_per_minute: int
    tokens_per_day: int
    # None means "no budget configured". The gateway refuses such a tenant: no spend without a cap.
    budget_month_micro_usd: int | None
    allowed_models: frozenset[str] = field(default_factory=frozenset)
    role: str = ROLE_APP
    allow_exact_cache: bool = False
    allow_semantic_cache: bool = False
    semantic_threshold: float = 0.95

    def may_use(self, *names: str) -> bool:
        return ANY_MODEL in self.allowed_models or any(name in self.allowed_models for name in names)


class TenantDirectory:
    def __init__(self, tenants: Iterable[Tenant]) -> None:
        self._tenants: dict[str, Tenant] = {}
        for tenant in tenants:
            if tenant.id in self._tenants:
                raise ValueError(f"duplicate tenant id: {tenant.id}")
            self._tenants[tenant.id] = tenant

    def get(self, tenant_id: str) -> Tenant:
        return self._tenants[tenant_id]

    def all(self) -> tuple[Tenant, ...]:
        return tuple(self._tenants.values())

    def authenticate(self, authorization: str | None) -> Tenant:
        """Return the tenant for an ``Authorization`` header, or raise the same 401 for every failure."""
        if authorization is None or not authorization.startswith(BEARER):
            raise unauthenticated()
        presented = authorization[len(BEARER) :].strip()
        if not presented:
            raise unauthenticated()
        digest = hash_key(presented)
        found: Tenant | None = None
        # Compare against every stored hash, without stopping early, in constant time per comparison.
        for tenant in self._tenants.values():
            for stored in tenant.key_hashes:
                if hmac.compare_digest(stored, digest):
                    found = tenant
        if found is None:
            raise unauthenticated()
        return found


def require_admin(tenant: Tenant) -> None:
    if tenant.role != ROLE_ADMIN:
        raise GatewayError(403, "admin_only", "This endpoint needs the platform-admin role.")


def load_tenants(path: Path, env: Mapping[str, str]) -> TenantDirectory:
    """Load tenant records from TOML. Keys come from the environment (``AIP_KEY_<TENANT_ID>``), never the file."""
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    tenants: list[Tenant] = []
    for tenant_id, item in raw.get("tenants", {}).items():
        env_name = "AIP_KEY_" + tenant_id.upper().replace("-", "_")
        key = env.get(env_name, "")
        hashes = tuple(item.get("key_hashes", ()))
        if key:
            hashes = (*hashes, hash_key(key))
        budget = item.get("budget_month_micro_usd")
        tenants.append(
            Tenant(
                id=tenant_id,
                team=str(item["team"]),
                key_hashes=hashes,
                requests_per_minute=int(item["requests_per_minute"]),
                tokens_per_day=int(item["tokens_per_day"]),
                budget_month_micro_usd=None if budget is None else int(budget),
                allowed_models=frozenset(str(name) for name in item.get("allowed_models", ())),
                role=str(item.get("role", ROLE_APP)),
                allow_exact_cache=bool(item.get("allow_exact_cache", False)),
                allow_semantic_cache=bool(item.get("allow_semantic_cache", False)),
                semantic_threshold=float(item.get("semantic_threshold", 0.95)),
            )
        )
    return TenantDirectory(tenants)
