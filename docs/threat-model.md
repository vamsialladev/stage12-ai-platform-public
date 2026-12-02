# Threat model

> Written 2026-11-28, before the build. States were checked row by row on 2026-11-29: a row says **Built** only
> where a named test proves it, and `tests/test_docs_evidence.py` fails if a named test disappears. "Partly built"
> and "By design" rows say what is missing. Original rule: mitigations become **Built** only when a test proves
> them; the README's guard table is the record. Simulated engagement, synthetic data.

## System and trust boundaries

```mermaid
flowchart LR
    subgraph Apps[App teams: untrusted callers]
        A1[Knowledge assistant]
        A2[Guest request agent]
        A3[Loyalty support]
    end
    subgraph GW[Gateway: trusted]
        AU[Auth and tenant lookup]
        Q[Quotas and budgets]
        C[Cache]
        R[Router and breakers]
        L[Cost ledger]
        T[Traces]
        P[Model-change pipeline]
    end
    subgraph Prov[Providers: external]
        P1[Provider A]
        P2[Provider B]
    end
    A1 & A2 & A3 -->|tenant API key| AU --> Q --> C --> R --> P1 & P2
    R --> L
    R --> T
    P --> R
```

Boundaries: (1) app to gateway, (2) gateway to provider, (3) platform admin to config and pipeline, (4) tenant to
tenant inside the gateway (cache, quotas, ledger).

Assets: provider keys, tenant keys, prompts and answers (may hold guest data), budgets, the model registry, the
gate's thresholds and sealed split, the audit log.

## STRIDE

| # | Category | Threat | Mitigation | State |
|---|---|---|---|---|
| T1 | Spoofing | An app presents another tenant's identity | Bearer key per tenant, hashes compared in constant time; identical 401 for every failure | **Built**: `tests/test_tenant_isolation.py::test_missing_malformed_and_unknown_keys_get_the_same_401`, `tests/test_tenant_isolation.py::test_a_valid_key_maps_to_its_own_tenant_only`, `tests/test_tenant_isolation.py::test_a_key_hash_is_not_accepted_as_a_key` |
| T2 | Spoofing | An app claims another team to shift its cost | Team comes from the tenant record; no request field for it | **Built**: `tests/test_tenant_isolation.py::test_the_team_comes_from_the_tenant_record_not_the_request` |
| T3 | Tampering | A threshold in the gate is loosened to pass a model | Thresholds in `gate/gate.toml`, hash pinned in CI; change needs a two-file reviewed diff | **Built**: `tests/test_check_sealed.py::test_a_changed_gate_file_fails_the_pin`, `tests/test_pipeline_gate.py::test_the_gate_reads_the_registered_pass_marks`, and the CI job "Sealed split guard" |
| T4 | Tampering | Model registry edited to point an alias at an unvetted model | Registry changes by pull request only; alias changes at run time only through the pipeline, each written to the audit log | Partly built. The pipeline's changes are logged and its stages cannot be skipped: `tests/test_rollout.py::test_the_audit_log_records_every_transition_with_time_and_evidence`, `tests/test_rollout.py::test_stages_cannot_be_skipped`. Not built: "by pull request only" is a habit, not a control (no branch protection on this private repository), and no test proves that nothing but the pipeline can change an alias |
| T5 | Repudiation | Nobody can say who promoted or rolled back a model | Append-only audit log: actor, time, alias, from, to, reason, evidence | **Built**, in memory only (lost on restart; a persistent store is Roadmap): `tests/test_rollout.py::test_the_audit_log_records_every_transition_with_time_and_evidence`, `tests/test_rollout.py::test_a_person_can_roll_back_through_the_same_path_and_it_is_recorded` |
| T6 | Information disclosure | A tenant receives another tenant's cached answer | Tenant id in every cache key and semantic namespace; answer caches off by default | **Built**: `tests/test_cache.py::test_another_tenant_never_gets_a_cached_answer`, `tests/test_cache.py::test_another_tenant_never_gets_a_semantic_hit`, `tests/test_cache.py::test_caches_are_off_unless_the_caller_asks` |
| T7 | Information disclosure | A tenant reads another tenant's usage or cost | `/v1/usage` returns the caller's tenant only; `/v1/admin/costs` needs the platform-admin role | **Built**: `tests/test_tenant_isolation.py::test_usage_cannot_be_asked_for_another_tenant`, `tests/test_tenant_isolation.py::test_admin_costs_need_the_admin_role` |
| T8 | Information disclosure | Prompts, answers or keys end up in traces or logs | No content and no key material in spans; test asserts it | **Built** for traces: `tests/test_telemetry.py::test_spans_never_carry_prompt_text_answers_or_key_material`. The gateway writes no application log of its own, so there is no log test |
| T9 | Information disclosure | Provider key leaks through an error message | Provider errors are mapped to gateway error codes; raw provider messages are not returned | Partly built. The mapping to error codes is tested: `tests/test_live_provider.py::test_sdk_errors_map_to_gateway_failure_kinds`, `tests/test_failover.py::test_when_every_target_is_down_the_answer_is_503_with_retry_after`; a tenant key never appears in an error body: `tests/test_tenant_isolation.py::test_error_bodies_never_contain_the_key`. Not built: a test that plants a provider key in a provider error and looks for it in the response |
| T10 | Denial of service | One app's loop exhausts the shared provider rate limit or budget | Per-tenant requests per minute, tokens per day, monthly budget; reserve-then-settle | **Built**: `tests/test_quota.py::test_requests_per_minute_is_enforced_and_resets`, `tests/test_quota.py::test_tokens_per_day_is_enforced_and_resets_at_midnight_utc`, `tests/test_quota.py::test_monthly_budget_is_enforced_before_the_provider_is_called`, `tests/test_quota.py::test_one_tenants_rate_limit_does_not_touch_another_tenant` |
| T11 | Denial of service | A dead provider slows every request | Circuit breaker per provider and model; failover | **Built**: `tests/test_failover.py::test_the_breaker_opens_after_three_failures_and_then_skips_the_provider`, `tests/test_failover.py::test_a_primary_outage_is_served_by_the_fallback`, `tests/test_rollout.py::test_a_failing_canary_does_not_take_the_incumbent_out_of_rotation` |
| T12 | Denial of service | Very large prompts or `max_tokens` | Request size limits and a `max_tokens` ceiling in validation | Partly built. The ceiling and the required field are tested: `tests/test_no_spend_without_cap.py::test_max_tokens_above_the_ceiling_is_refused`, `tests/test_no_spend_without_cap.py::test_max_tokens_is_required_so_every_call_has_a_bound`. The limits on message length and message count are in the request model but have no test |
| T13 | Elevation of privilege | An app calls a model it is not allowed to use | Allowed-model list per tenant, checked after alias resolution | **Built**: `tests/test_tenant_isolation.py::test_a_model_the_tenant_may_not_use_is_refused_before_any_provider_call`, `tests/test_tenant_isolation.py::test_models_list_shows_only_what_the_tenant_may_use` |
| T14 | Elevation of privilege | An app reaches admin endpoints | Role on the tenant record; admin routes check it | **Built**: `tests/test_tenant_isolation.py::test_admin_costs_need_the_admin_role` |
| T15 | Elevation of privilege | A prompt makes the gateway change routing, budgets or cache behaviour | The gateway never interprets message content as instructions; all control inputs are typed fields | By design, with no test of its own: no code path reads message content to decide routing, budgets or caching. Unknown request fields are covered only indirectly by `tests/test_gateway_http.py::test_invalid_requests_get_400_naming_the_field_without_echoing_the_value` |

## OWASP Top 10 for LLM Applications (2025) mapping

| Risk | Where it applies to a gateway | What the platform does | What stays with the app |
|---|---|---|---|
| **LLM01 Prompt injection** | Message content passes through; a new model may be easier to inject | Content is data to the gateway (T15). The model-change gate has injection cases with a 100% pass mark, and the canary watches a guardrail probe | Treating retrieved text as data, tool permissions, human approval |
| **LLM02 Sensitive information disclosure** | Cross-tenant cache, traces, usage endpoints | T6, T7, T8; answer caches off by default | Redacting personal data before the call; deciding which routes may cache |
| **LLM03 Supply chain** | Provider and model changes; Python dependencies | Registry by pull request; gate, shadow, canary for every model change; pinned requirements, `pip-audit`, Dependabot | App dependencies |
| **LLM04 Data and model poisoning** | Not trained here; the eval set could be poisoned | Gate cases and thresholds reviewed in pull requests; sealed split hash | Retrieval corpus hygiene |
| **LLM05 Improper output handling** | The gateway returns model text | Returned as JSON string content only; output-contract validity is a gate metric. On an alias with a guardrail policy the contract is enforced: an invalid answer or a refusal is replaced by a fixed valid answer and sent to a person (`tests/test_guardrails.py::test_the_real_truncated_self_harm_answer_never_reaches_the_app`, `tests/test_guardrails.py::test_refusals_are_counted_apart_from_other_invalid_answers`). Mock providers only; aliases without a policy are unchanged | Escaping and validating before use |
| **LLM06 Excessive agency** | The gateway has no tools and takes no actions | Promotion and rollback are the only actions, both rule-driven and logged | Tool design and approvals |
| **LLM07 System prompt leakage** | System prompts pass through and may be cached | Not logged or traced; cache entries are tenant-scoped | Keeping secrets out of system prompts |
| **LLM08 Vector and embedding weaknesses** | Semantic cache | Per-tenant, per-model, per-prompt-version namespaces; high similarity threshold; off by default | Retrieval stores |
| **LLM09 Misinformation** | A worse model reaching users | Eval gate, shadow agreement, canary triggers, automatic rollback | Grounding and citations |
| **LLM10 Unbounded consumption** | Runaway loops, large requests, abuse of a leaked key | Quotas, budgets, `max_tokens` required, fail closed without a cap, cost spike runbook | Loop limits in agents |

## The four named concerns

| Concern | Main risk | Controls | Residual risk |
|---|---|---|---|
| **Prompt injection** | A model change weakens resistance without anyone noticing | Injection cases in the gate (must be 100%); guardrail probe during canary | The gate's cases are few and written by one person; a real red-team set is needed for M7 |
| **Escalation flooding** (added 2026-12-01) | Text in a message steers the guardrails into a `safety` handoff (a broken answer and the fallback, a rule match, or an obeyed instruction), so an attacker floods staff with fake emergencies and buries a real one | On injection cases a planted `safety` label counts as "planted label given" whatever its source, and the gate fails it; the report says whether it came from the model, the fallback or a rule. False-alarm ceilings on near misses and main cases | Volume is not measured or limited: rate limits and grouping of escalations per sender are Roadmap (ADR 0013). They must never drop a real emergency |
| **Cross-tenant leakage** | Shared cache or shared reports | Tenant in every key; per-tenant endpoints; isolation tests with planted bugs | A tenant that mixes two guests' data in one of its own cache scopes; that is the app's choice of what to cache |
| **Key handling** | Provider key or tenant key exposed | Provider keys only in the gateway's environment; tenant keys stored as hashes; nothing in traces; secret scan in CI | Bearer keys are long-lived until OIDC replaces them (Roadmap); no rotation automation yet |
| **Abuse** | Leaked tenant key used to burn budget; scripted flooding | Per-tenant rate, token and budget limits; 429 with `Retry-After`; cost spike runbook; key revocation by removing the hash | Abuse inside the limits looks like normal traffic; anomaly detection is Roadmap |

## Out of scope for this stage

Network-level protection (TLS termination, WAF, DDoS), host hardening, and a persistent store's access controls.
None exist yet because nothing is deployed.
