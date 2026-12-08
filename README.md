# Websplitter

Websplitter captures one publicly accessible seed page as an inspectable Crawl Snapshot.
It uses Python's standard library and does not render JavaScript.

## Capture one page

```powershell
python -m websplitter capture https://example.com/story --output .\workspace\run-001
```

By default, the capture:

- checks the source site's `robots.txt` before fetching the page;
- sends no cookies or credentials and blocks private/local network hosts;
- saves discovered linked Assets only from the seed page's origin;
- stores linked documents as original bytes without OCR or text extraction.

Use `--boundary https://example.com/` to explicitly set the allowed Asset origin. The
boundary must match the seed origin. `--allow-private` disables the private-host check;
use it only for trusted local fixtures or test servers.

The output directory contains a human-readable `snapshot.json` with the source URL,
fetch time, HTTP status, and SHA-256 content hash; `pages/index.md` with semantic
content; `pages/metadata.json` with available content-significant metadata; and
`assets.json` with linked Asset provenance and metadata. Original Asset bytes are kept
under `assets/`. Raw page HTML and visual styles are not written to the workspace.

Unsupported or inaccessible seeds exit with a non-zero status and a reason on stderr.

## Development checks

```powershell
python -m unittest discover -s tests -v
python -m mypy --check-untyped-defs websplitter
python -m ruff check websplitter tests
```
