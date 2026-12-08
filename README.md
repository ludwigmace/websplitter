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

## Development checks

```powershell
python -m pytest
python -m mypy websplitter
python -m ruff check .
```
