# Websplitter

Websplitter creates an inspectable, bounded Crawl Snapshot from one or more publicly
accessible seed pages. Crawling uses Python's standard library; optional headless
Chromium rendering is available for clearly incomplete JavaScript app shells.

## Complete OpenCode workflow

The project-local `website-content-reorganization` skill in
`.opencode/skills/website-content-reorganization/SKILL.md` guides a complete run from
seed URLs through Crawl Snapshots, Clean Pages, Page Summaries, Site Proposals, and
approved Content Skills. Ask OpenCode to use that skill to follow the workflow. It
pauses for Site Proposal approval before Content Skill generation and for Skill Test
review before Content Skill approval. Extraction and summary quality remain inspectable
without requiring approval. Crawled content may be processed by the model provider
configured for OpenCode; processing is not guaranteed to be local-only.
Each capture, summary, proposal, proposal-review, Content Skill, and Skill Test stage
also has an independently invokable OpenCode skill under `.opencode/skills/`.

The workflow is optional. Every stage command below remains independently usable for
targeted work or existing snapshots.

## Capture a Source Site

```powershell
python -m websplitter capture https://example.com/story https://example.com/about `
  --output .\workspace\run-001
```

All seeds in one Crawl Snapshot must fit the configured boundary; choose separate
snapshots if seeds need different boundaries. Duplicate normalized and canonical URLs
are deduplicated across seeds.

By default, the capture follows same-site links and URLs in the site's `robots.txt`
sitemaps, up to 20 pages, two link levels, and 60 seconds. Use `--max-pages`,
`--max-depth`, and `--max-seconds` to adjust those limits. `--max-asset-bytes` sets
the per-Asset download limit.

The capture:

- checks the source site's `robots.txt` before fetching pages, sitemaps, or Assets;
- sends no cookies or credentials and blocks private/local network hosts by default;
- stays within the configured site boundary and checks redirects against it;
- records captured, skipped, and failed pages and Assets in `crawl-report.json`;
- stores linked documents as original bytes without OCR or text extraction.

Use `--boundary https://example.com/docs/` to narrow the boundary to a path on the
seed origin. `--allow-private` disables the private-host check; use it only for trusted
local fixtures or test servers.

Pages with no readable content in their initial HTML are rendered in a headless
Chromium browser. Rendering is also triggered for clearly incomplete placeholder or
short app-shell content, while ordinary readable static pages are left alone. Install
the optional browser dependency and browser binary with
`python -m pip install ".[render]"` and `python -m playwright install chromium`.
Rendering uses a fresh unauthenticated browser context and applies the same configured
site boundary, robots rules, and crawl deadline; browser requests outside those rules
are blocked. A missing browser or rendering failure is recorded as a page failure.

The output directory contains `snapshot.json` with crawl limits and page count;
`pages/` with one Clean Page Markdown file and provenance metadata per captured page;
`assets.json` with linked Asset provenance and metadata; and `crawl-report.json` with
the outcomes of pages, Assets, and sitemaps. Original Asset bytes are kept under
`assets/`. Raw page HTML and visual styles are not written to the workspace.
Captured pages include advisory `extraction_flags` in `crawl-report.json` when the Clean
Page is unusually sparse relative to a substantial response or is dominated by links.
Each flag explains the signal to inspect; these notes do not block later stages.

Each Crawl Snapshot has a unique `snapshot_id`. Reusing an output directory keeps the
previous point-in-time files under `history/<snapshot_id>/` and places the new snapshot
at the requested output path, so existing commands continue to use the latest run.

Unsupported or inaccessible seeds exit with a non-zero status and a reason on stderr.

## Generate Page Summaries

```powershell
python -m websplitter summarize .\workspace\run-001
```

This creates `page-summaries.json` with one evidence-checked Page Summary for each
Clean Page. The configured OpenCode model provider receives the Clean Page content and
recorded Asset metadata for processing. Processing is **not guaranteed to be
local-only**; review the provider's data-handling terms before summarizing sensitive
content. The command displays this notice before processing, and the output records the
provider and notice as provenance.

Summaries cite source lines from their Clean Page or recorded Asset metadata. Unsupported
claims are left unknown and likely generation or evidence problems are listed per page
for inspection; summaries do not require individual approval. Linked Asset file contents
are not interpreted. The artifact records its Crawl Snapshot ID and fingerprints of its
source files.

## Generate Site Proposals

```powershell
python -m websplitter propose .\workspace\run-001
```

This uses `page-summaries.json` to create `site-proposals.json` with up to three alternative
Site Proposals. Each proposal includes its organizing lens, purpose, audience, rationale,
tradeoffs, page membership, and navigation outline. Proposal claims cite supported Page
Summary fields and the corresponding source evidence. Overlapping page membership must be
explained; Clean Pages without a supported assignment are listed as unplaced. Invalid or
unsupported model output is rejected and recorded for inspection. The configured model
provider may process crawled content; the command displays the same processing notice as
summary generation. Site Proposals record their Crawl Snapshot and Page Summary
provenance. `review` marks stale Site Proposals and their approvals as stale. If a Clean
Page changes, regenerate its Page Summaries before regenerating Site Proposals; if only a
Page Summary changes, regenerate Site Proposals directly.

## Review and Approve Site Proposals

```powershell
python -m websplitter review .\workspace\run-001
```

Review lists each Site Proposal, its approval state, purpose, audience, rationale, tradeoffs,
page membership, and any generation issues. The `site-proposals.json` artifact is formatted
human-readable JSON and can be edited directly before approval. Extraction and proposal
quality issues remain inspectable; they do not require a separate approval gate.

Approve exactly the selected proposal IDs. Any proposal not selected by this command is left
unapproved:

```powershell
python -m websplitter approve .\workspace\run-001 habitat-restoration
```

Approval is recorded on each proposal in `site-proposals.json`. Content Skill generation
must first require the selected proposal through the approval guard, which refuses
unapproved proposals.

## Generate a Content Skill

Generate one project-local OpenCode Content Skill for an approved Site Proposal:

```powershell
python -m websplitter skill .\workspace\run-001 habitat-restoration
```

The skill is written to `.opencode/skills/<proposal-id>/SKILL.md`. Its supporting
`references/sources.md` links to the proposal's original Clean Pages and lists their
evidence IDs; the source corpus is not copied into the skill instructions. Skill
generation sends proposal and source evidence to the configured OpenCode model provider.
The command displays the processing notice before generation; processing is not
guaranteed to be local-only. The Content Skill retains provenance to its Site Proposal.
`skill-review` marks stale Skills and their test/approval state; a stale Skill cannot be
approved. Editing an upstream artifact invalidates only downstream work that depends on
it. Regenerated artifacts and previous approval decisions are retained under
`history/revisions/` for comparison.

## Test and Approve a Content Skill

Propose representative tests from the approved proposal and its Clean Page evidence:

```powershell
python -m websplitter skill-tests .\workspace\run-001 habitat-restoration
```

This writes editable suggestions to
`.opencode/skills/<proposal-id>/tests.json`. Each case has a question or task, expected
behavior, category (scope, terminology, source grounding, or unknown handling), and
source evidence IDs. Review the JSON and edit any tasks or expectations before running
the cases. Test suggestions cite only evidence available in their referenced Clean
Pages; unknown-information cases check that the Skill does not guess.

Run the reviewed cases after editing:

```powershell
python -m websplitter skill-test .\workspace\run-001 habitat-restoration
```

For faster iteration, select one or more reviewed case IDs with repeatable
`--case-id` options:

```powershell
python -m websplitter skill-test .\workspace\run-001 habitat-restoration `
  --case-id terminology `
  --case-id unknown-publication-date
```

Selected runs save only executed results and are marked `partial` unless every current
case was selected. Unknown IDs are rejected before model processing, and duplicate IDs
run only once. A partial run resets approval and cannot approve the Content Skill; run
all current cases (or explicitly select all of them) in a full-scope run before approval.

Each case asks the configured model to answer while following the Content Skill, then
evaluates the response against the expected points and source evidence. The artifact
records answers, pass/fail results, evaluator findings, and citations. A run resets
approval to unapproved. Inspect the cases, known limitations, and current approval
state with:

```powershell
python -m websplitter skill-review .\workspace\run-001 habitat-restoration
```

Approve a Skill only after its tests have run:

```powershell
python -m websplitter skill-approve .\workspace\run-001 habitat-restoration
```

Failed cases block approval by default. To accept them, explicitly opt in and record
the known limitations; the approval is then marked `approved_with_accepted_failures`:

```powershell
python -m websplitter skill-approve .\workspace\run-001 habitat-restoration `
  --accept-failures `
  --limitations "The available sources do not establish publication dates."
```

## Development checks

```powershell
python -m pytest
python -m mypy websplitter
python -m ruff check .
```
