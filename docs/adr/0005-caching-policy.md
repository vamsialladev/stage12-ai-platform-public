# ADR 0005: Caching policy

Status: Accepted (2026-11-28, decided while owner away)

## Context

Stage 9 measured caching on the loyalty workflow: answer caching was unsafe there (910 look-alike message pairs,
0 shared correct answers), and provider prompt caching was the safe win. Its backlog noted that an answer cache
could fit a gateway for public, non-personal questions. A shared gateway makes one more failure possible: one
tenant receiving another tenant's cached answer.

## Decision

Three layers, each with its own rule:

| Layer | Default | Rule |
|---|---|---|
| **Provider prompt caching** (the provider re-reads a stable prefix at a lower price) | On | The gateway marks the system prompt as the cacheable prefix; cached tokens are priced at the model's cache-read rate |
| **Exact answer cache** | Off; the caller opts in per request (`cache.mode = "exact"`) and the tenant must allow it | Same key, same answer |
| **Semantic answer cache** | Off; the tenant must allow it and the caller must ask (`cache.mode = "semantic"`) | Only within one tenant, model version and prompt version; similarity at or above the tenant's threshold (default 0.95) |

**Every cache key and every semantic namespace includes:** tenant id, resolved model id, model version, prompt
version, and the generation settings (`max_tokens`). The exact key also includes the full message list. A change in
any of them is a miss. Entries expire (default 15 minutes). Errors are never cached. A model change (promotion or
rollback) changes the model id and version, so old entries are unreachable by construction.

Answers that depend on a person (a booking, a member's points) must not use either answer cache. The gateway cannot
tell, so the default is off and the tenant guide says which routes may opt in.

## Alternatives considered

| Option | For | Against |
|---|---|---|
| One shared cache across tenants | Highest hit rate | Cross-tenant leakage by design |
| Semantic cache on by default | Cost savings appear without work | Stage 9's evidence: look-alike questions with different correct answers |
| No answer cache at all | Safest | Gives up the one case where it is safe: public questions with a fixed answer |
| Key on prompt text only | Simple | A new model or prompt version would serve old answers |

## Consequences

Hit rates will be low unless an app team opts in. Cached answers are returned with `cache.status` set, cost 0, and
are still counted in the request quota. The mock semantic cache uses a simple bag-of-words vector; a real embedding
model is a paid dependency and waits for approval.

## What would change this

Measured hit rate and wrong-reuse rate on real public questions (M7), using a public dataset.
