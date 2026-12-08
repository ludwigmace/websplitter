---
name: website-content-reorganization
description: Guide a complete, review-gated Websplitter run from a Source Site to approved Content Skills.
---

# Reorganize Source Site content

Use this workflow when a developer wants to move from a Source Site to reviewed Site
Proposals and approved Content Skills. The stages are separate CLI commands: a developer
may also run any stage independently without invoking this workflow.

## Data processing notice

Crawled content may be sent to the model provider configured for OpenCode during Page
Summary, Site Proposal, Content Skill, and Skill Test processing. Processing is **not
guaranteed to be local-only**. Before continuing, tell the developer to review the
provider's data-handling terms and confirm the Source Site is appropriate to process.
Do not describe local artifacts or an OpenCode installation as proof of local-only
processing.

## 1. Choose seeds and a run directory

Ask for the seed URL or URLs, the intended site boundary, and any crawl limits. The
`capture` command takes one seed URL per Crawl Snapshot. For multiple seeds, create a
separate run directory and Crawl Snapshot for each seed so each result retains its own
source and provenance. Do not silently combine or broaden their boundaries.

Create a new, developer-chosen run directory for each snapshot, then capture each seed:

```sh
python -m websplitter capture https://example.com/guide \
  --output workspace/run-001 \
  --boundary https://example.com/ \
  --max-pages 20 --max-depth 2 --max-seconds 60
```

Keep the configured boundary at the narrowest suitable same-site scope. The crawler
respects `robots.txt`, records skipped and failed pages, and does not fetch authenticated
content. Private or loopback hosts are blocked unless a developer explicitly enables
`--allow-private` for a trusted local fixture. If publicly visible pages need JavaScript
rendering, install the optional Playwright browser dependencies before capture. Capturing
again to an existing run directory archives the prior Crawl Snapshot under `history/`;
each run retains its own `snapshot_id`.

## 2. Inspect extraction without an approval gate

Inspect `snapshot.json`, `crawl-report.json`, `assets.json`, the `pages/` Clean Pages,
and any saved Assets. Check captured, skipped, and failed outcomes and correct seed,
boundary, or limit choices if needed. Extraction quality and Page Summary quality are
inspectable, but **do not require an approval decision**. A failed or restricted
non-seed page is recorded; it does not by itself block later stages.

## 3. Generate and inspect Page Summaries

Run the summary stage for each Crawl Snapshot:

```sh
python -m websplitter summarize workspace/run-001
```

Inspect `page-summaries.json` for missing, uncertain, or unsupported observations and
check each claim's Clean Page or Asset-metadata evidence. Do not add an approval gate
for summaries. Page summaries must leave unsupported facts unknown.

## 4. Generate, review, and approve Site Proposals

Generate candidate Site Proposals:

```sh
python -m websplitter propose workspace/run-001
python -m websplitter review workspace/run-001
```

Review and, where needed, edit `site-proposals.json`. Check each proposal's purpose,
audience, organizing lens, page membership, navigation, rationale, tradeoffs, and source
citations. Confirm every Clean Page is assigned or explicitly unplaced, and that any
overlapping membership is explained. Generation and extraction notes remain visible;
they are not an extraction-quality approval gate.

Pause for the developer to choose the Site Proposals. Approve only the selected IDs:

```sh
python -m websplitter approve workspace/run-001 wetland-guidance
```

Do not generate a Content Skill for an unapproved proposal. The CLI enforces this gate.

## 5. Generate and test a Content Skill per approved proposal

For each approved proposal, generate its project-local Content Skill and proposed
source-grounded Skill Tests:

```sh
python -m websplitter skill workspace/run-001 wetland-guidance
python -m websplitter skill-tests workspace/run-001 wetland-guidance
```

Review the generated `.opencode/skills/<proposal-id>/SKILL.md`, supporting
`references/sources.md`, and `tests.json`. Confirm references lead to the relevant
Clean Pages and evidence IDs. Edit the suggested test tasks or expectations as needed;
generated expectations are not authoritative. Ensure the Skill Tests cover scope,
terminology, source grounding, and handling of unknown information.

Run the reviewed Skill Tests and inspect the results:

```sh
python -m websplitter skill-test workspace/run-001 wetland-guidance
python -m websplitter skill-review workspace/run-001 wetland-guidance
```

Only approve after the tests have run against the current Skill, source evidence, and
reviewed test cases:

```sh
python -m websplitter skill-approve workspace/run-001 wetland-guidance
```

Failed tests block approval by default. If the developer explicitly accepts failures,
record their known limitations:

```sh
python -m websplitter skill-approve workspace/run-001 wetland-guidance \
  --accept-failures \
  --limitations "Describe the accepted limitation."
```

If a Skill, source, or test case changes after execution, rerun the tests before approval.
Repeat generation, review, testing, and approval separately for each approved proposal.
If an upstream artifact changes, use `review` and `skill-review` to identify stale
downstream work. Regenerate Page Summaries after Clean Page changes, then regenerate
Site Proposals and any affected Content Skills; stale approvals cannot be reused.

## Standalone stages

The workflow is guidance, not a prerequisite or a combined command. `capture`,
`summarize`, `propose`, `review`, `approve`, `skill`, `skill-tests`, `skill-test`,
`skill-review`, and `skill-approve` remain independently usable for existing snapshots,
targeted reruns, or developer-directed stage work. Preserve their approval checks even
when a stage is run outside this workflow.
