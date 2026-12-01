# ADR 0010: Pre-registered gate and a sealed held-out split kept out of git

Status: Accepted (2026-11-28, decided while owner away)

## Context

A gate whose pass marks are chosen after seeing results proves nothing. Stage 11 also showed that held-out labels
committed to a repository stay in its history and block a later public release.

## Decision

- The gate's evals, metrics, pass marks, shadow checks and rollback triggers are written in
  `gate/preregistration.md` and `gate/gate.toml`, and merged **before** any gateway or pipeline code.
- The gate code reads its thresholds from `gate/gate.toml`. CI pins that file's SHA-256 (`gate/gate.toml.sha256`),
  so a threshold cannot change without a visible, reviewed diff in two files.
- Cases are split into **dev** (in the repository, used by CI) and **held-out** (sealed). The held-out file lives in
  `sealed/`, which is git-ignored. Only its SHA-256 is committed (`gate/sealed.sha256`). CI fails if any held-out
  file is tracked.
- The held-out split is scored **once**, at the end, with `scripts/check_sealed.py --verify` confirming the hash
  first. Until then no held-out number exists and none is reported.

## Alternatives considered

| Option | For | Against |
|---|---|---|
| Held-out cases in the repository | CI can run them | They become dev cases the first time someone reads a failure; they stay in history |
| Held-out cases as an encrypted file or Actions secret | CI can run them unseen | A secret is a hard stop while the owner is away; proposed to the owner in the handoff |
| No held-out split | Less work | Nothing checks that the mock models were not tuned to the cases |

## Consequences

CI gates on the dev split only. The sealed file exists on the owner's machine alone; losing it means writing a new
split (the hash would then change, visibly). I wrote both the cases and the mock models, so the mock-phase gate
shows that the mechanism works, not that a model is good. Real evidence comes from M7 with a public dataset.

## What would change this

The owner approving an Actions secret for the sealed split (then CI can run the final scoring on demand).
