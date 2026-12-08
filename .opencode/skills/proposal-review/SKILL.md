---
name: proposal-review
description: Inspect, edit, and approve Site Proposals for an existing Crawl Snapshot.
---

# Review Site Proposals

Use this stage to help the developer inspect or edit candidate Site Proposals. Check
their purpose, audience, organizing lens, rationale, tradeoffs, membership, navigation,
source evidence, unplaced pages, and stale status. The human-readable
`site-proposals.json` may be edited directly.

Run the existing review command:

```sh
python -m websplitter review workspace/run-001
```

Pause and ask which proposal IDs the developer approves. Approve only those IDs using
the existing gate:

```sh
python -m websplitter approve workspace/run-001 wetland-guidance
```

Never approve by inference and never generate a Content Skill for an unapproved or
stale proposal. Extraction and proposal quality notes are inspectable, not separate
approval gates.
