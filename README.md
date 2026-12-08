# Websplitter

Websplitter creates an inspectable, bounded Crawl Snapshot from a publicly accessible
seed page. It uses Python's standard library and does not render JavaScript.

## Capture a Source Site

```powershell
python -m websplitter capture https://example.com/story --output .\workspace\run-001
```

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
Chromium browser. Install the optional browser dependency and browser binary with
`python -m pip install ".[render]"` and `python -m playwright install chromium`.
Rendering uses a fresh unauthenticated browser context and applies the same configured
site boundary, robots rules, and crawl deadline; browser requests outside those rules
are blocked. A missing browser or rendering failure is recorded as a page failure.

The output directory contains `snapshot.json` with crawl limits and page count;
`pages/` with one Clean Page Markdown file and provenance metadata per captured page;
`assets.json` with linked Asset provenance and metadata; and `crawl-report.json` with
the outcomes of pages, Assets, and sitemaps. Original Asset bytes are kept under
`assets/`. Raw page HTML and visual styles are not written to the workspace.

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
are not interpreted.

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
summary generation.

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
guaranteed to be local-only.

## Development checks

```powershell
python -m pytest
python -m mypy websplitter
python -m ruff check .
```
