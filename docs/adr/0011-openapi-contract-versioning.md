# ADR 0011: A versioned OpenAPI contract with an additive-only compatibility test

Status: Accepted (2026-11-28, decided while owner away)

## Context

Every AI app will depend on the gateway's API. A field that disappears breaks all of them at once.

## Decision

- The contract for major version 1 is committed as `contracts/gateway-v1.openapi.json`. The major version is in the
  URL (`/v1/...`) and in the `X-Gateway-Api-Version` response header.
- A compatibility test compares the contract with the specification the running app generates. Within a major
  version the app may **add** (paths, optional request fields, response fields). It may not remove a path, method,
  response status, or response field, add a required request field, or change a field's type. Any of those fails CI.
- The checker itself is tested with planted breaking changes.
- A breaking change means a new contract file and a new URL prefix (`/v2`), with `/v1` served until its consumers
  have moved.

The request shape is the gateway's own, close to the common chat-completions shape, with three required additions:
`max_tokens` (ADR 0003), `prompt_version` (ADR 0005), and an optional `cache` block.

## Alternatives considered

| Option | For | Against |
|---|---|---|
| Copy one provider's API exactly | Existing SDKs work unchanged | Ties the contract to one vendor; no place for prompt version or cache mode |
| Generated spec only, no committed contract | Nothing to maintain | A breaking change passes CI unnoticed |
| Snapshot test (generated spec must equal the file) | Very strict | Fails on harmless additions and framework upgrades; trains people to regenerate without reading |
| Consumer-driven contract tests (Pact) | Each app states what it needs | The consumers are in other repositories that this stage must not touch |

## Consequences

The contract is written by hand and is smaller than the generated specification. The apps keep their current
provider clients until the owner approves migrating them (other repositories are read-only here).

## What would change this

A second major version, or app teams asking for a provider-compatible endpoint (add it as a separate path).
