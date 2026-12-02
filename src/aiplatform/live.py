"""Live mode: settings, a preflight that never prints a value, and the platform wired to a real provider.

    python -m aiplatform.live          # preflight: prints set / missing / invalid for each setting, nothing else

Settings come from the process environment first, then from ``.env`` in the repository root (git-ignored).
Nothing here looks for a key anywhere else.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from aiplatform.clock import Clock
from aiplatform.guardrails import GuardrailPolicy
from aiplatform.providers.anthropic_live import PROVIDER_NAME, AnthropicProvider, MessagesClient, make_client
from aiplatform.providers.base import Provider
from aiplatform.quota import require_cap_for_live
from aiplatform.registry import load_registry
from aiplatform.service import Platform
from aiplatform.tenants import TenantDirectory
from aiplatform.tokens import upper_bound_all

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT / ".env"
LIVE_MODELS_TOML = ROOT / "config" / "models.live.toml"

MODE = "AIP_PROVIDER_MODE"
CAP = "AIP_SPEND_CAP_USD"
KEY = "ANTHROPIC_API_KEY"
KEY_PREFIX = "sk-ant-"

SET = "set"
MISSING = "missing"
INVALID = "invalid"


def parse_env(text: str) -> dict[str, str]:
    """``NAME=value`` lines. Blank lines and ``#`` comments are skipped; matching quotes around a value are removed."""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[name.strip()] = value
    return out


def settings(environ: Mapping[str, str] | None = None, env_file: Path = ENV_FILE) -> dict[str, str]:
    environ = os.environ if environ is None else environ
    merged = parse_env(env_file.read_text(encoding="utf-8")) if env_file.is_file() else {}
    merged.update({name: value for name, value in environ.items() if value != ""})
    return merged


@dataclass(frozen=True)
class Finding:
    name: str
    status: str
    note: str = ""


def preflight(env: Mapping[str, str]) -> list[Finding]:
    """Status per setting. A note never contains a value."""
    findings: list[Finding] = []

    mode = env.get(MODE, "")
    if not mode:
        findings.append(Finding(MODE, MISSING, "must be 'live' for a real-model run"))
    elif mode != "live":
        findings.append(Finding(MODE, INVALID, "must be 'live' for a real-model run"))
    else:
        findings.append(Finding(MODE, SET))

    cap = env.get(CAP, "")
    if not cap.strip():
        findings.append(Finding(CAP, MISSING, "no spend without a cap"))
    else:
        try:
            require_cap_for_live("live", cap)
        except ValueError:
            findings.append(Finding(CAP, INVALID, "must be a number greater than zero"))
        else:
            findings.append(Finding(CAP, SET))

    key = env.get(KEY, "")
    if not key:
        findings.append(Finding(KEY, MISSING, "add it to .env in this repository; never paste it into a chat"))
    elif not key.startswith(KEY_PREFIX) or len(key) < 20 or any(ch.isspace() for ch in key):
        findings.append(Finding(KEY, INVALID, "does not look like a provider key"))
    else:
        findings.append(Finding(KEY, SET))
    return findings


def ready(findings: list[Finding]) -> bool:
    return all(finding.status == SET for finding in findings)


def render(findings: list[Finding]) -> str:
    return "\n".join(f"{f.name}: {f.status}" + (f" ({f.note})" if f.note else "") for f in findings)


def build_live_platform(
    env: Mapping[str, str],
    clock: Clock,
    client: MessagesClient | None = None,
    wrap: Callable[[Provider], Provider] | None = None,
    guardrails: Mapping[str, GuardrailPolicy] | None = None,
) -> Platform:
    """The gateway core against the real provider. Refuses without a cap; reserves with a high token bound.

    ``wrap`` puts something around the provider port (a live run waits out rate limits there). ``guardrails``
    (policies by alias) makes it a guarded platform: "no policy, no service" (registration 008).
    """
    cap = require_cap_for_live("live", env.get(CAP))
    if client is None:
        findings = preflight(env)
        if not ready(findings):
            raise RuntimeError("live preflight failed:\n" + render(findings))
        client = make_client(env[KEY])
    provider: Provider = AnthropicProvider(client)
    if wrap is not None:
        provider = wrap(provider)
    return Platform(
        TenantDirectory([]),
        load_registry(LIVE_MODELS_TOML),
        {PROVIDER_NAME: provider},
        clock,
        platform_cap_micro_usd=cap,
        estimate_tokens=upper_bound_all,
        live=True,
        guardrails=guardrails,
    )


def main() -> int:
    findings = preflight(settings())
    print(render(findings))
    return 0 if ready(findings) else 1


if __name__ == "__main__":
    sys.exit(main())
