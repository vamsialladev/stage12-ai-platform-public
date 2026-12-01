# Plan: a clean public repository (`stage12-ai-platform-public`)

> Prepared 2026-12-01. **Approved by the owner on 2026-12-01**, once GitHub Actions worked again. This repository
> stays private.
> Simulated engagement for a fictional hotel group.

## What it is

A public copy of this repository, so the case study and the portfolio can link to the code. It has:

- **Fresh history:** one first commit, made from a checked export. None of this repository's history, commit
  messages or branches.
- **No sealed held-out data,** and no git-ignored data: the sealed splits, the public dataset files and the cases
  built from them, `.env`, the local answer records with full text.
- **A CI check that fails if sealed data ever appears** in the tree or in any commit
  (`.github/workflows/public-guard.yml`).

## What is in place now (built and tested here, no spend, nothing published)

| Piece | What it does | Proof |
|---|---|---|
| `scripts/check_public_tree.py` | Fails on a sealed or data path; on a file with the same bytes as a registered sealed file, under any name; on a JSON case record (`id` and `text`) from a sealed split (`H-`, `lh`, `lhi`); on a key-shaped string (except a test line marked `fake-secret`); on an email address not on the public list. It prints file names and rules, never the content | `tests/test_check_public_tree.py`; four planted bugs in `tests/mutations.toml` |
| `scripts/export_public.py --out PATH` | Unpacks the committed tree at HEAD (`git archive`, so nothing git-ignored can come along), leaves out `docs/session-handoff.md`, runs the check, and deletes the export if the check fails. Writes `PUBLIC_EXPORT.json` with the source commit | Same test file |
| `.github/workflows/public-guard.yml` | Runs the check on the tree, then on every commit in history, then a gitleaks secret scan | Runs here once GitHub Actions works again; copied as-is to the public repository |
| A trial export (2026-12-01, scratchpad only) | The first attempt was **refused by the guard** on two made-up test fixtures, which are now marked. The second was clean: 176 files from `20be9ed`. In a copy with one local-only commit and no remote, the guard and the whole exported test suite passed | Verification log rows 62 and 63 |

## What the public copy leaves out, and why

| Left out | Why |
|---|---|
| `sealed/` (both sealed splits) | Never committed anywhere; the export can't see them. Only their hashes are public (`gate/sealed.sha256`) |
| `data/` (MultiWOZ files, the 330 dev cases built from them, full answer records) | Never committed. Registration 004: no dataset text in the repository. Anyone can rebuild the cases with `scripts/build_live_cases.py` from the pinned dataset commit |
| `.env`, keys | Never committed; gitleaks and the key-shape rule check anyway |
| `docs/session-handoff.md` | An internal working note: owner decisions, account limits, key expiry, billing. Not secret, but not for the public. What it points to is in the verification log, the registrations and the ADRs, which stay |
| This repository's history | Commit messages and old trees are not reviewed for publication. A fresh first commit is |

What stays: the code, tests, registrations, gate files, ADRs, the verification log, stored results (labels, counts,
ids, the committed answer file with dataset answers withheld where invalid), README, CHANGELOG, LICENSE.

## Steps, once the owner approves

Run on the laptop, in a new folder outside this repository:

1. Build and check the export from the commit you want to publish:

   ```powershell
   .venv\Scripts\python.exe scripts\export_public.py --out C:\projects\project1\stage12-ai-platform-public
   ```

2. Read the export once: README first screen, the links, `PUBLIC_EXPORT.json`. Search it for "private".
3. Make the fresh history, authored with the public no-reply address (GitHub declines pushes that carry the
   private address):

   ```powershell
   cd C:\projects\project1\stage12-ai-platform-public
   git init -b main
   git -c user.name="Vamsi Alla" -c user.email="339370878+vamsialladev@users.noreply.github.com" add -A
   git -c user.name="Vamsi Alla" -c user.email="339370878+vamsialladev@users.noreply.github.com" commit -m "Initial public release of Stage 12: AI Platform"
   ```

4. Create the repository and push (this is the step that makes it public):

   ```powershell
   gh repo create vamsialladev/stage12-ai-platform-public --public --source . --push --description "A shared model gateway and a pre-registered model-change process, with guardrails. Simulated hotel group, synthetic data."
   ```

5. Turn on secret scanning, push protection and Dependabot alerts; add topics and the website link.
6. Check that the "Public guard" workflow is green on the first commit.
7. Only then: link it from the case study (draft PR #25 on the site) and the README.

## Decisions for the owner

| # | Decision | Recommended answer |
|---|---|---|
| 1 | Approve creating the public repository | Yes, after GitHub Actions works again, so its first CI run can go green |
| 2 | Publish `docs/session-handoff.md`? | No (left out by default) |
| 3 | Publish the committed answer file of the mechanics test (`results/live/mechanics-*-answers.jsonl`)? | Yes: valid answers are labels; invalid answers to dataset messages are already withheld; the safety-set answers are to synthetic messages |
| 4 | Licence | MIT, as in this repository |

## Limits

- The email rule allows a fixed list. A new public address must be added to the list first.
- The sealed-record rule knows the sealed id prefixes used so far (`H-`, `lh`, `lhi`, and `ow` for the owner's
  safety set). A new sealed split with a new prefix must be added to `SEALED_ID` in the same change.
- The check reads text files and compares hashes of all files. A sealed case pasted into an image would pass.
