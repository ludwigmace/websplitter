---
name: page-summaries
description: Generate and inspect evidence-based Page Summaries for an existing Crawl Snapshot.
---

# Generate Page Summaries

Use this stage to summarize Clean Pages without creating Site Proposals or imposing an
approval step. Ask which existing Crawl Snapshot to use.

Crawled content may be sent to the configured model provider; processing is not
guaranteed to be local-only. Remind the developer to check the provider's data-handling
terms before proceeding.

Run the existing CLI:

```sh
python -m websplitter summarize workspace/run-001
```

Inspect `page-summaries.json` for missing or uncertain fields, evidence references, and
per-page issues. Unsupported observations should remain unknown. Also inspect any
`extraction_flags` in `crawl-report.json` and the referenced Clean Pages. Do not treat
these quality notes as approval gates. If a Clean Page changes, regenerate its Page
Summary before using it downstream.
