# ADR 0009: A model registry as a reviewed data file, with deprecation and retirement dates

Status: Accepted (2026-11-28, decided while owner away)

## Context

Providers publish deprecation and retirement dates. Apps find out when calls start failing. Prices, routes and
allowed models are spread across app configs.

## Decision

One registry, loaded from `config/models.toml` and changed only by pull request. Per model: id, provider, version,
status (`active`, `deprecated`, `retired`), deprecation date, retirement date, prices per million tokens (input,
cached input, output), and the ordered fallback route. Aliases map a stable name to one model.

Behaviour by status and date:

| State | Gateway behaviour |
|---|---|
| Active | Served |
| Deprecated (or past its deprecation date) | Served, with a warning in the response and `Deprecation` / `Sunset` headers |
| Retired (or past its retirement date) | Refused with 410 `model_retired`; never routed to, even as a fallback |

A report (`scripts/deprecation_report.py`) lists every model and alias that retires within 90 days, so the
model-change pipeline starts in time. The date is passed in, so tests are fixed in time.

## Alternatives considered

| Option | For | Against |
|---|---|---|
| A database table with an admin UI | Change without a deploy | No review trail by default; more to build |
| Read model lists from provider APIs | Always current | Providers do not expose prices and dates consistently; network dependency at start-up |
| Let each app pin its own model | No shared state | The current problem |

## Consequences

A price or date change needs a pull request. The registry holds mock models only in this phase; real model ids,
prices and dates are filled in from the providers' documentation when M7 is approved, and checked against it then.

## What would change this

Model changes more often than weekly, or non-engineers needing to edit the registry.
