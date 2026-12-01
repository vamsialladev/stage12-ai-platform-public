# Architecture decision records

One file per major choice. Each has: context, decision, alternatives considered, consequences, and what would change
the decision. Status is `Accepted` (decided while the owner was away, open to review) unless it says otherwise.

| ADR | Decision |
|---|---|
| [0001](0001-thin-gateway-in-python.md) | Build a thin gateway in Python rather than adopt an off-the-shelf one, for this stage |
| [0002](0002-tenant-auth-hashed-keys.md) | Per-tenant API keys, stored as hashes; the team comes from the tenant record |
| [0003](0003-quotas-reserve-then-settle.md) | Three quotas, reserve-then-settle, and fail closed without a budget |
| [0004](0004-routing-failover-breaker.md) | Ordered targets, retry only retryable errors, a circuit breaker per provider |
| [0005](0005-caching-policy.md) | Exact cache opt-in, semantic cache off by default, tenant and versions in every key |
| [0006](0006-cost-attribution-ledger.md) | An append-only ledger in whole micro-dollars from provider-reported usage |
| [0007](0007-otel-genai-traces.md) | OpenTelemetry GenAI spans, no prompt or answer text |
| [0008](0008-model-change-pipeline.md) | Eval gate, then shadow, then canary, with automatic rollback |
| [0009](0009-model-registry.md) | A model registry as a reviewed data file, with deprecation and retirement dates |
| [0010](0010-preregistered-gate-sealed-split.md) | Pre-registered gate and a sealed held-out split kept out of git |
| [0011](0011-openapi-contract-versioning.md) | A versioned OpenAPI contract with an additive-only compatibility test |
| [0012](0012-ci-only-tests-and-planted-bugs.md) | Tests run only in GitHub Actions; every guard is proven with a planted bug |
| [0013](0013-guardrails-around-any-model.md) | Guardrails around any model. **Built against mocks:** output contract with a fallback, refusal routing. **Roadmap:** input filters, repair attempt, gate on model plus guardrails |
