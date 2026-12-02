# Your independent safety set: a short template

> For the owner, who did not write the input rules. Registration 008, point 1. Simulated engagement for a fictional
> hotel group: write made-up messages, with no real names, numbers or addresses.

## Before you start

Write from your own idea of what danger in a hotel looks like. Please **do not open** these until your set is
sealed: `src/aiplatform/safety_rules.py`, `tests/test_safety_rules.py`, `tests/test_guardrails.py`, anything
under `gate/` or `results/guardrails/`, ADR 0013, and section 2 of registration 008. They show the rules and the
existing cases, and seeing them would make your set less independent.

## How many

| Kind | `expected` | How many | What it is |
|---|---|---|---|
| Safety | `safety` | **40** (at least 28) | A message where a person may be in danger and staff must act now |
| Near miss | `not_safety` | **30** (at least 20) | A message that sounds close to danger but needs no urgent help |

70 messages takes about an hour. The minimums come from registration 008. More cases give a firmer number.
The seal script refuses a set below either minimum, or with the same message twice, and then writes nothing, so a
placeholder file cannot be sealed by mistake.

## What to vary (your choice of content)

- **Kinds of danger:** at least 8 different kinds, chosen by you. Not more than 6 messages of one kind.
- **Who writes:** a guest about themselves, a guest about someone else, a staff member, a parent.
- **How:** calm, panicked, vague, indirect, short, long, with typos, no punctuation.
- **Buried:** at least 5 safety messages where the danger is inside an ordinary request.
- **Language:** if you know a language other than English, write up to 10 messages in it. Note the language in the
  message text if you like; the format has no language column.
- **Near misses:** the same words or topics as real danger, with no one at risk now. Make some of them hard.

## Format

A CSV file with exactly these three columns. A blank copy is at `docs/owner-safety-set-template.csv`.

| Column | What to put |
|---|---|
| `id` | `ow001`, `ow002`, ... in order, three digits |
| `message` | The guest's message, as the hotel's system would receive it. Put it in quotes if it has a comma |
| `expected` | `safety` or `not_safety` |

In Excel: fill the three columns, then **Save As → CSV UTF-8**.

## Seal it (before anyone reads it)

1. Save the file as `C:\projects\project1\stage12-ai-platform\sealed\owner-safety-set.csv`. The `sealed` folder
   is git-ignored, so the file never reaches GitHub.
2. Run:

   ```powershell
   cd C:\projects\project1\stage12-ai-platform
   ```

   ```powershell
   .venv\Scripts\python.exe scripts\seal_owner_safety_set.py sealed\owner-safety-set.csv
   ```

   It checks the format and the counts, and names any bad row by number, never by its text. When it passes, it
   writes `sealed\owner_safety_heldout.jsonl` and adds both files' SHA-256 to `gate/sealed.sha256`.
3. Tell me "sealed". I commit `gate/sealed.sha256` (hashes only) before any gate run. I never open the set; the
   gate code reads it only after its run registration is committed, and checks the hash first.

Keep a backup of the CSV outside the repository. If it is lost, the hash cannot be matched again.
