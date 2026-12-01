# ADR 0012: Tests run only in GitHub Actions; every guard is proven with a planted bug

Status: Accepted (2026-11-28, owner's instruction for where tests run; the method is decided while owner away)

## Context

The owner's laptop is running another session's benchmark, so no test or stack may run on it. Separately, a guard
test that cannot fail is worse than no test: it reports safety that isn't there.

## Decision

- `pytest`, `mypy`, the overhead benchmark and every stack run only in GitHub Actions. Only `ruff` (lint and
  format, under a second) runs locally before a push.
- A CI job (`mutation-proof`) plants one bug per guard: it copies the repository, applies a single small source
  change that removes the guard (for example, dropping the tenant id from the cache key), runs the guard's tests,
  and requires them to **fail**. It then repeats for the next guard. A planted bug that no test catches fails the
  job.
- The list of planted bugs is data (`tests/mutations.toml`): file, the exact text to replace, the replacement, and
  the tests that must fail. Each replacement must match exactly once, so a refactor cannot silently skip a proof.
- The job writes a report (guard, planted bug, tests that failed) as an artifact; the README's guard table is copied
  from a real run.

## Alternatives considered

| Option | For | Against |
|---|---|---|
| A mutation-testing tool (mutmut, cosmic-ray) | Broad, automatic | Hundreds of mutants and long runs; does not answer "is each named guard proven?" directly |
| Bug switches in the code (`if PLANT_BUG:`) | Easy to run | Leaves bypass switches in production code |
| Show the red test once by hand | Fast | Not repeatable; rots as the code changes |

## Consequences

Each iteration costs a CI round. The job adds roughly one short test run per guard. Proofs cover the named guards,
not every line.

## What would change this

The laptop being free (run tests locally first), or the guard list growing enough to justify a mutation tool.
