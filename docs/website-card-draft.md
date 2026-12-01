# Website card: in a draft pull request, not published

> Simulated engagement for a fictional hotel group. Synthetic cases. Updated 2026-12-01.

The card and the case study live in the site repository, in a **draft** pull request
([vamsialladev.github.io#25](https://github.com/vamsialladev/vamsialladev.github.io/pull/25)): auto-merge off, the
case study `noindex`. Publishing is the owner's call. This file used to hold the draft entry; the pull request is
now the one place for it.

## Entry in the site's `data/projects.json` (as in the draft pull request)

Status `Built`: code and case study public, no live link (this stage has no hosted app).

```json
{
  "stage": 12,
  "name": "AI Platform: Model Gateway and Safe Model Changes",
  "status": "Built",
  "links": [
    { "label": "Case study", "url": "projects/ai-platform.html" },
    { "label": "GitHub", "url": "https://github.com/vamsialladev/stage12-ai-platform-public" }
  ]
}
```

## What must not appear on the card

- A number that is not in `results/`, or a mock number without the word "mock".
- "Production", "customers", "saved": this is a simulation.
- A link to the private working repository.
- The title "Forward Deployed Engineer" as a held title.
