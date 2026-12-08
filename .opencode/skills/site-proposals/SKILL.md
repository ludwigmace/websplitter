---
name: site-proposals
description: Generate source-backed Site Proposals from Page Summaries in an existing Crawl Snapshot.
---

# Generate Site Proposals

Use this stage when a Crawl Snapshot already has current Page Summaries and the
developer wants candidate Site Proposals only. Do not approve proposals on the
developer's behalf.

Crawled content may be sent to the configured model provider; processing is not
guaranteed to be local-only. Remind the developer to check the provider's data-handling
terms before proceeding.

Run the existing CLI:

```sh
python -m websplitter propose workspace/run-001
```

Inspect `site-proposals.json` for generation issues and provenance. The separate
proposal-review stage handles editing and approval. If the Clean Pages changed, refresh
their Page Summaries first; if only Page Summaries changed, regenerate proposals.
