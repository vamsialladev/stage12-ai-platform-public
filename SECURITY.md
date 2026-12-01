# Security

> Simulated engagement for a fictional hotel group. Synthetic data. Mock providers only: nothing here is deployed.

- **Threat model (STRIDE) and OWASP Top 10 for LLM Applications mapping:** [docs/threat-model.md](docs/threat-model.md).
- **Governance mapping (NIST AI RMF, ISO/IEC 42001):** [docs/governance.md](docs/governance.md).
- **Which guards are proven, and how:** the "Guards" table in the [README](README.md). Each one has a test and a
  planted bug that makes the test fail (`tests/mutations.toml`, CI job "Planted-bug proofs").

## Secrets

- No secret is committed. `.env` is git-ignored; `.env.example` holds names only.
- Tenant API keys are never stored: the gateway keeps SHA-256 hashes. Keys in tests are generated at run time.
- No provider key exists yet (mock providers; no real call has been made). In live mode the key is read from the
  environment or from `.env` in this folder, by the gateway only; apps never hold it. `python -m aiplatform.live`
  reports each setting as set, missing or invalid and never prints a value. Live mode refuses to start without a
  spend cap, and the Docker image contains no `.env` (checked in CI).
- CI scans the full git history with gitleaks on every push and pull request.

## The sealed held-out split

The model-change gate's held-out cases are not in this repository. Only their SHA-256 is
(`gate/sealed.sha256`). CI fails if a held-out file is ever tracked.

## Reporting a problem

This is a portfolio repository. Email vamsialla.dev@gmail.com.

## Known limits

- Bearer keys are long-lived; OIDC workload identity is Roadmap (ADR 0002).
- State is in memory in one process: quotas, cache, breakers and the cost ledger reset on restart (ADR 0003, 0006).
- No TLS, WAF or network controls exist, because nothing is deployed.
- The mock semantic cache uses a bag-of-words vector, not a real embedding model.
