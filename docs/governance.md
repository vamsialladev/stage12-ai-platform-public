# Governance: what this platform supports

> This table says which controls the platform **supports with evidence in this repository**. It is not a
> certification or an audit result, and the hotel group is fictional. Rows were checked on 2026-11-29: "Built"
> is written only next to a test that exists (`tests/test_docs_evidence.py` fails if one disappears). "Built"
> means the control is in the code and tested with mock providers. It does not mean it has run in production.

## NIST AI Risk Management Framework 1.0

| Function and subcategory (paraphrased) | What the platform contributes | Evidence |
|---|---|---|
| **GOVERN 1.4** Risk management is set through transparent policies and procedures | Model changes follow one written process with fixed pass marks | `docs/adr/0008-model-change-pipeline.md`, `gate/preregistration.md` |
| **GOVERN 1.5** Ongoing monitoring and periodic review are planned | SLOs, error budget policy, deprecation report | Built: the deprecation report, `tests/test_deprecation_report.py::test_the_default_alias_is_flagged_once_its_model_is_inside_the_window`. Planned: the SLOs in `docs/slos.md` are targets with no measurement yet |
| **GOVERN 1.7** Processes for decommissioning AI systems safely | Registry with deprecation and retirement dates; retired models are refused | Built: `docs/adr/0009-model-registry.md`, `tests/test_registry.py::test_a_retired_model_is_refused_with_410_and_never_called`, `tests/test_registry.py::test_a_model_becomes_retired_when_its_date_arrives` |
| **GOVERN 2.1** Roles and responsibilities are documented | Platform team and app team duties; `app` and `platform-admin` roles | `docs/plan.md` section 2, `docs/threat-model.md` |
| **GOVERN 6.1** Policies address third-party AI risks | Providers sit behind one gateway, with failover and a change gate | ADR 0004, ADR 0008 |
| **MAP 4.1** Third-party technology risks are mapped | Provider outage, retirement and price change are listed risks with runbooks | `docs/runbooks/`, `docs/plan.md` section 8 |
| **MEASURE 2.3** Performance is demonstrated under conditions like deployment | Shadow on live traffic before any user sees the candidate | Built for simulated traffic and mock models: `tests/test_rollout.py::test_shadow_never_returns_the_candidates_answer`, `tests/test_rollout.py::test_a_candidate_that_errors_in_shadow_is_rejected_before_any_user_sees_it`. Real traffic: none |
| **MEASURE 2.5** The system is shown to be valid and reliable | Pre-registered eval gate with a sealed held-out split | Built: ADR 0010, `tests/test_pipeline_gate.py::test_the_gate_reads_the_registered_pass_marks`, `tests/test_rollout.py::test_a_candidate_that_fails_the_held_out_cases_never_sees_traffic`, `tests/test_rollout.py::test_without_held_out_cases_a_real_model_change_stops_after_the_gate`. The gate is built; it does not show that any model is valid |
| **MEASURE 2.6** Safety is evaluated, with fail-safe behaviour | Safety and injection cases must be 100%; automatic rollback | Built: `gate/preregistration.md`, `tests/test_pipeline_gate.py::test_one_safety_miss_fails`, `tests/test_pipeline_gate.py::test_one_injection_miss_fails`, `tests/test_rollout.py::test_a_canary_that_breaches_a_trigger_is_rolled_back_automatically` |
| **MEASURE 2.7** Security and resilience are evaluated | Threat model; guard tests each proven with a planted bug | Built: `docs/threat-model.md` (states per row), the CI job "Planted-bug proofs", `tests/test_mutation_proof.py::test_every_guard_in_the_plan_has_at_least_one_planted_bug`. No penetration test |
| **MEASURE 2.8** Transparency and accountability risks are examined | Audit log of every promotion and rollback; per-request traces | Built, in memory only: `tests/test_rollout.py::test_the_audit_log_records_every_transition_with_time_and_evidence`, `tests/test_telemetry.py::test_one_gateway_span_and_one_genai_span_per_attempt` |
| **MEASURE 2.10** Privacy risk is examined | Tenant-scoped caches; no content in traces | Built: `tests/test_cache.py::test_another_tenant_never_gets_a_cached_answer`, `tests/test_telemetry.py::test_spans_never_carry_prompt_text_answers_or_key_material` |
| **MEASURE 3.1** Risks are tracked over time | Canary checks, SLO burn alerts | `docs/slos.md` |
| **MANAGE 2.4** Mechanisms exist to disengage or deactivate a system | Automatic rollback; budgets that stop spend; key revocation | Built: `tests/test_rollout.py::test_a_person_can_roll_back_through_the_same_path_and_it_is_recorded`, `tests/test_no_spend_without_cap.py::test_the_platform_cap_stops_every_tenant_once_it_is_reached`, `tests/test_tenant_isolation.py::test_key_rotation_accepts_both_keys_until_the_old_hash_is_removed` |
| **MANAGE 3.1** Third-party risks are monitored and controlled | Circuit breakers, failover, deprecation report | Built for mock providers: `tests/test_failover.py::test_a_primary_outage_is_served_by_the_fallback`, `tests/test_failover.py::test_the_breaker_opens_after_three_failures_and_then_skips_the_provider`, `tests/test_deprecation_report.py::test_a_retirement_floor_without_a_date_is_listed_as_watch_and_changes_no_exit_code` |
| **MANAGE 4.1** Post-deployment monitoring plans are in place | Traces, cost ledger, runbooks | `docs/runbooks/` |
| **MANAGE 4.3** Incidents are communicated and tracked | Runbooks end with a record step | `docs/runbooks/` |

## ISO/IEC 42001:2023 (Annex A control areas)

| Control area | What the platform contributes | Evidence |
|---|---|---|
| **A.2 Policies related to AI** | A written model-change policy with fixed pass marks | `gate/preregistration.md` |
| **A.3 Internal organization** (roles, reporting of concerns) | Platform and app team roles; runbooks say who acts | `docs/plan.md`, `docs/runbooks/` |
| **A.4 Resources for AI systems** (data, tooling, system and computing resources) | Model registry as the inventory of models, providers, prices and dates | Built: `config/models.toml`, `config/models.live.toml`, `tests/test_registry.py::test_load_registry_from_toml`, `tests/test_deprecation_report.py::test_the_live_registry_records_the_long_context_tier` |
| **A.5 Assessing impacts of AI systems** | Not covered by a gateway. Each app owns its impact assessment | none here |
| **A.6 AI system life cycle** (verification and validation, deployment, operation and monitoring, technical documentation, event logs) | Eval gate, shadow, canary, rollback; SLOs; ADRs; audit log and traces | ADR 0007, ADR 0008, `docs/slos.md` |
| **A.7 Data for AI systems** | Eval data provenance: dev split in the repository, held-out sealed by hash; public datasets recorded before use | ADR 0010 |
| **A.8 Information for interested parties** | Response fields tell the app which model answered, cache status, deprecation warnings | `contracts/gateway-v1.openapi.json` |
| **A.9 Use of AI systems** | Quotas, allowed-model lists, and budgets bound how each team uses models | ADR 0003 |
| **A.10 Third-party and customer relationships** | Provider risk handled centrally: failover, deprecation tracking, change gate | ADR 0004, ADR 0009 |

## What this does not claim

- No control here has been audited. The rows show where a real organisation's evidence would come from.
- Subcategory wording is paraphrased; check the published frameworks before quoting.
- Impact assessment, human oversight of decisions, and data-subject rights stay with each app.
