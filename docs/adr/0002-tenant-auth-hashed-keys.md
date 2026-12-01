# ADR 0002: Per-tenant API keys, stored as hashes

Status: Accepted (2026-11-28, decided while owner away)

## Context

Each app (tenant) must be identified on every request. Quotas, cost and cache scope all hang off that identity. The
apps must never hold a provider key again.

## Decision

- Each tenant gets a gateway API key, sent as `Authorization: Bearer <key>`.
- The gateway stores only the SHA-256 of each key and compares hashes in constant time (`hmac.compare_digest`).
- The tenant record carries the **team**, the allowed models, the quotas and the role (`app` or `platform-admin`).
  The team used for cost attribution always comes from the record, never from the request.
- Provider keys exist only inside the gateway's provider adapters, read from the environment in live mode.
- A missing, malformed or unknown key gets the same 401 body, so a caller cannot probe which keys exist.

## Alternatives considered

| Option | For | Against |
|---|---|---|
| OIDC workload identity (short-lived tokens) | No long-lived secret; the right answer in production | Needs an identity provider; out of scope for a mock phase |
| mTLS between apps and the gateway | Strong, no bearer secret | Certificate operations; nothing to learn from it with mock providers |
| Tenant id in a plain header | Trivial | Not authentication: any app could claim to be another |
| Plaintext keys in config | Simple | A config leak becomes a key leak |

## Consequences

Key rotation means adding a second hash to the tenant, then removing the old one (the record holds a list). Keys in
tests are generated at run time; no key is committed.

## What would change this

Any real deployment: move to OIDC workload identity (Roadmap), keep the tenant record as the source of team and
quotas.
