"""App factory for running the gateway locally against the mock providers.

    uvicorn aiplatform.app:create --factory --app-dir src

Tenant keys come from the environment (``AIP_KEY_<TENANT_ID>``). The HTTP app serves mock providers only: live
mode fails at start-up, with or without a spend cap. The live provider is reached from ``aiplatform.live``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from fastapi import FastAPI

from aiplatform.clock import SystemClock
from aiplatform.demo import GUARDRAILS_TOML, TENANTS_TOML, build_platform
from aiplatform.gateway import create_app
from aiplatform.guardrails import load_policies
from aiplatform.quota import require_cap_for_live
from aiplatform.tenants import load_tenants


def create(env: Mapping[str, str] | None = None) -> FastAPI:
    env = os.environ if env is None else env
    mode = env.get("AIP_PROVIDER_MODE", "mock")
    cap = require_cap_for_live(mode, env.get("AIP_SPEND_CAP_USD"))
    if mode == "live":
        raise RuntimeError(
            "The HTTP app in live mode is not built yet (M7c). Live calls run only from scripts/live_smoke.py."
        )
    platform, _ = build_platform(
        SystemClock(),
        tenants=load_tenants(TENANTS_TOML, env),
        platform_cap_micro_usd=cap,
        # A missing or broken policy file stops the app at start-up: a triage alias is not served unguarded.
        guardrails=load_policies(GUARDRAILS_TOML),
    )
    return create_app(platform)
