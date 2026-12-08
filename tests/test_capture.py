import hashlib
import json
import subprocess
import sys
import threading
import unittest
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import ClassVar

PAGE = b"""<!doctype html>
<html><head><title>Field Notes</title>
<meta name="author" content="Riley Example">
<meta name="description" content="Notes from the field">
<style>body { color: red }</style></head>
<body><header>Company header <img src="/assets/header.png" alt="Site logo"></header>
<nav>Global navigation</nav><aside class="global-navigation">Global aside navigation</aside>
<main><nav aria-label="Breadcrumb"><a href="/">Home</a> &gt; <a href="#stories">Stories</a></nav>
<article><h1>Field Notes</h1><p>Read the
<a href="/stories/river">river story</a>.</p><h2>Observations</h2>
<aside class="related-content"><p><a href="#related">Related river story</a></p></aside>
<ul><li>Water levels rose.</li><li>Birds returned.</li></ul>
<table><thead><tr><th>Month</th><th>Level</th></tr></thead>
<tbody><tr><td>June</td><td>High</td></tr></tbody></table>
<img src="/assets/map.png" alt="River map">
<img src="/disallowed/asset.png" alt="Robots-blocked asset">
<img src="https://outside.example/private.png" alt="Out-of-boundary image">
<p><a href="/assets/report.pdf">Download the field report</a></p>
</article></main>
<footer>Global footer</footer></body></html>"""
IMAGE = b"\x89PNG\r\n\x1a\noriginal-image-bytes"
CHROME_IMAGE = b"\x89PNG\r\n\x1a\nsite-logo"
PDF = b"%PDF-1.7\noriginal-document-bytes"
STORY_PAGE = b"<html><body><main><article><h1>River story</h1><p>River detail.</p></article></main></body></html>"
URL_TEST_PAGE = b"""<html><body><main><article>
<h1>URL variants</h1>
<a href="/alias?edition=one">Alias</a>
<a href="/variant?edition=one#chapter">One</a>
<a href="/variant?edition=two">Two</a>
<a href="/variant?edition=two&utm_source=email">Tracked two</a>
</article></main></body></html>"""
INCOMPLETE_PAGE = (
    b"<html><body><main><article><h1>Loading</h1><p>Please wait.</p></article></main>"
    + b"<script>" + (b"placeholder(); " * 100) + b"</script></body></html>"
)
CLUTTERED_PAGE = (
    b"<html><body><main><article><h1>Directory</h1>"
    + b"".join(
        f'<p><a href="/stories/{index}">Related story {index}</a></p>'.encode()
        for index in range(15)
    )
    + b"</article></main></body></html>"
)
FAILURES_PAGE = b"""<html><body><main><article>
<h1>Failure cases</h1>
<a href="/private">Private</a>
<a href="/disallowed/page">Robots blocked</a>
<a href="https://outside.example/page">Outside</a>
<img src="/assets/map.png" alt="Too large">
</article></main></body></html>"""
BOUNDARY_PAGE = b"""<html><body><main><article>
<h1>Boundary</h1>
<a href="/scope/inside">Inside</a>
<a href="/outside">Outside</a>
<a href="/scope/redirect">Redirect outside</a>
</article></main></body></html>"""
JAVASCRIPT_PAGE = b"""<!doctype html>
<html><head><title>Rendered Field Report</title>
<meta name="description" content="A report rendered for visitors"></head>
<body><header>Global navigation</header><main id="content"></main>
<script>
document.querySelector("#content").innerHTML =
  '<article><h1>Rendered field report</h1><p>River levels are recovering.</p>' +
  '<a href="/stories/river">Read the river story</a>' +
  '<img src="/assets/map.png" alt="Rendered river map"></article>';
</script></body></html>"""
JAVASCRIPT_POLICY_PAGE = b"""<!doctype html><html><body><main id="root"></main>
<script>
document.querySelector("#root").innerHTML =
  '<article><h1>Policy page</h1>' +
  '<a href="/stories/river">In-boundary story</a>' +
  '<a href="/disallowed/page">Robots-restricted story</a>' +
  '<a href="https://outside.example/page">Outside story</a></article>';
</script></body></html>"""
JAVASCRIPT_EMPTY_PAGE = b"""<!doctype html><html><body><main></main>
<script>throw new Error("rendering did not produce page content");</script></body></html>"""
JAVASCRIPT_PLACEHOLDER_PAGE = b"""<!doctype html><html><body><main id="app">
<h1>Loading</h1><p>Please wait...</p></main><script>
document.querySelector("#app").innerHTML =
  '<article><h1>Complete habitat guide</h1>' +
  '<p>Native plants restore wetland habitats for birds.</p></article>';
</script></body></html>"""


class FixtureHandler(BaseHTTPRequestHandler):
    requested_paths: ClassVar[set[str]] = set()
    request_counts: ClassVar[dict[str, int]] = {}

    def do_GET(self):
        self.requested_paths.add(self.path)
        self.request_counts[self.path] = self.request_counts.get(self.path, 0) + 1
        if self.path == "/scope/redirect":
            self.send_response(302)
            self.send_header("Location", "/outside")
            self.end_headers()
            return
        if self.path == "/stories/river":
            body, status, content_type = STORY_PAGE, 200, "text/html"
        elif self.path == "/private":
            body, status, content_type = b"Sign-in required", 401, "text/html"
        elif self.path == "/unsupported":
            body, status, content_type = IMAGE, 200, "image/png"
        elif self.path == "/alias?edition=one":
            body, status, content_type = (
                (
                    b'<html><head><link rel="canonical" href="/variant?edition=one"></head>'
                    b"<body><main><article><h1>Alias content</h1></article></main></body></html>"
                ),
                200,
                "text/html",
            )
        elif self.path.startswith("/variant?"):
            edition = self.path.partition("=")[2].split("#", 1)[0]
            body, status, content_type = (
                f"<html><body><main><article><h1>Edition {edition}</h1></article></main></body></html>".encode(),
                200,
                "text/html",
            )
        elif self.path == "/url-tests":
            body, status, content_type = URL_TEST_PAGE, 200, "text/html"
        elif self.path == "/incomplete":
            body, status, content_type = INCOMPLETE_PAGE, 200, "text/html"
        elif self.path == "/cluttered":
            body, status, content_type = CLUTTERED_PAGE, 200, "text/html"
        elif self.path == "/failures":
            body, status, content_type = FAILURES_PAGE, 200, "text/html"
        elif self.path == "/scope":
            body, status, content_type = BOUNDARY_PAGE, 200, "text/html"
        elif self.path == "/scope/inside":
            body, status, content_type = STORY_PAGE, 200, "text/html"
        elif self.path == "/scope/javascript-resource":
            body, status, content_type = (
                b'<html><body><main></main><script src="/outside-script.js"></script></body></html>',
                200,
                "text/html",
            )
        elif self.path == "/javascript":
            body, status, content_type = JAVASCRIPT_PAGE, 200, "text/html"
        elif self.path == "/javascript-policy":
            body, status, content_type = JAVASCRIPT_POLICY_PAGE, 200, "text/html"
        elif self.path == "/javascript-empty":
            body, status, content_type = JAVASCRIPT_EMPTY_PAGE, 200, "text/html"
        elif self.path == "/javascript-placeholder":
            body, status, content_type = JAVASCRIPT_PLACEHOLDER_PAGE, 200, "text/html"
        if self.path == "/robots.txt":
            body, status, content_type = (
                f"User-agent: *\nDisallow: /disallowed\nAllow: /\nSitemap: http://127.0.0.1:{self.server.server_port}/sitemap.xml\n".encode(),
                200,
                "text/plain",
            )
        elif self.path == "/sitemap.xml":
            body, status, content_type = (
                f"<sitemapindex><sitemap><loc>http://127.0.0.1:{self.server.server_port}/pages.xml</loc></sitemap></sitemapindex>".encode(),
                200,
                "application/xml",
            )
        elif self.path == "/pages.xml":
            body, status, content_type = (
                f"<urlset><url><loc>http://127.0.0.1:{self.server.server_port}/sitemap-only</loc></url></urlset>".encode(),
                200,
                "application/xml",
            )
        elif self.path == "/assets/map.png":
            body, status, content_type = IMAGE, 200, "image/png"
        elif self.path == "/assets/header.png":
            body, status, content_type = CHROME_IMAGE, 200, "image/png"
        elif self.path == "/assets/report.pdf":
            body, status, content_type = PDF, 200, "application/pdf"
        elif self.path in {"/stories/river", "/sitemap-only"}:
            body, status, content_type = STORY_PAGE, 200, "text/html"
        elif self.path not in {
            "/private",
            "/unsupported",
            "/stories/river",
            "/sitemap-only",
            "/sitemap.xml",
            "/pages.xml",
            "/url-tests",
            "/incomplete",
            "/cluttered",
            "/failures",
            "/scope",
            "/scope/inside",
            "/scope/javascript-resource",
            "/javascript",
            "/javascript-policy",
            "/javascript-empty",
            "/javascript-placeholder",
            "/alias?edition=one",
        } and not self.path.startswith("/variant?"):
            body, status, content_type = PAGE, 200, "text/html; charset=utf-8"
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class CaptureCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.seed_url = f"http://127.0.0.1:{cls.server.server_port}/"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def run_capture(self, output):
        return self.capture_url(self.seed_url, output, allow_private=True)

    def capture_url(self, url, output, allow_private=False, options=()):
        args = [
            sys.executable,
            "-m",
            "websplitter",
            "capture",
            url,
            "--output",
            str(output),
        ]
        if allow_private:
            args.append("--allow-private")
        args.extend(options)
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_seed_creates_inspectable_snapshot_and_semantic_clean_page(self):
        with TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "snapshot"
            result = self.run_capture(output)

            self.assertEqual(result.returncode, 0, result.stderr)
            snapshot = json.loads((output / "snapshot.json").read_text(encoding="utf-8"))
            self.assertEqual(snapshot["source_url"], self.seed_url)
            self.assertEqual(snapshot["response_status"], 200)
            self.assertEqual(snapshot["content_hash"], hashlib.sha256(PAGE).hexdigest())
            datetime.fromisoformat(snapshot["fetched_at"])

            page = (output / "pages" / "index.md").read_text(encoding="utf-8")
            self.assertIn("# Field Notes", page)
            self.assertIn("## Observations", page)
            self.assertIn("- Water levels rose.", page)
            self.assertIn("| Month | Level |", page)
            self.assertIn("| June | High |", page)
            self.assertIn("[river story](/stories/river)", page)
            self.assertIn("[Home](/)", page)
            self.assertIn("[Stories](#stories)", page)
            self.assertIn("[Related river story](#related)", page)
            self.assertNotIn("Company header", page)
            self.assertNotIn("Global navigation", page)
            self.assertNotIn("Global aside navigation", page)
            self.assertNotIn("Global footer", page)
            self.assertNotIn("color: red", page)
            self.assertNotIn("<article", page)

            metadata = json.loads((output / "pages" / "metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(metadata["author"], "Riley Example")
            self.assertEqual(metadata["description"], "Notes from the field")

    def test_linked_assets_are_preserved_with_source_relationships(self):
        with TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "snapshot"
            result = self.run_capture(output)

            self.assertEqual(result.returncode, 0, result.stderr)
            assets = json.loads((output / "assets.json").read_text(encoding="utf-8"))
            self.assertEqual(len(assets), 2)
            image = next(asset for asset in assets if asset["filename"] == "map.png")
            document = next(asset for asset in assets if asset["filename"] == "report.pdf")
            self.assertEqual(image["source_page_url"], self.seed_url)
            self.assertEqual(image["alt"], "River map")
            self.assertEqual(image["media_type"], "image/png")
            self.assertEqual((output / image["path"]).read_bytes(), IMAGE)
            self.assertEqual(document["media_type"], "application/pdf")
            self.assertEqual((output / document["path"]).read_bytes(), PDF)
            self.assertEqual(document["relationship"], "linked-document")

    def test_inaccessible_and_unsupported_seeds_fail_clearly(self):
        with TemporaryDirectory() as temp_dir:
            inaccessible = self.capture_url(
                f"http://127.0.0.1:{self.server.server_port}/private",
                Path(temp_dir) / "inaccessible",
                allow_private=True,
            )
            unsupported = self.capture_url(
                f"http://127.0.0.1:{self.server.server_port}/unsupported",
                Path(temp_dir) / "unsupported",
                allow_private=True,
            )

        self.assertNotEqual(inaccessible.returncode, 0)
        self.assertIn("inaccessible (HTTP 401)", inaccessible.stderr)
        self.assertNotEqual(unsupported.returncode, 0)
        self.assertIn("unsupported seed content type: image/png", unsupported.stderr)

    def test_private_hosts_are_not_requested_by_default(self):
        with TemporaryDirectory() as temp_dir:
            result = self.capture_url(
                self.seed_url,
                Path(temp_dir) / "blocked",
                allow_private=False,
            )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("private or local hosts are blocked", result.stderr)

    def test_seed_disallowed_by_robots_is_not_captured(self):
        with TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "disallowed"
            result = self.capture_url(
                f"http://127.0.0.1:{self.server.server_port}/disallowed",
                output,
                allow_private=True,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("disallowed by robots.txt", result.stderr)
            self.assertFalse((output / "snapshot.json").exists())
            report = json.loads((output / "crawl-report.json").read_text(encoding="utf-8"))
            seed_outcome = next(
                page for page in report["pages"] if page["url"].endswith("/disallowed")
            )
            self.assertEqual(seed_outcome["status"], "skipped")
            self.assertIn("robots.txt", seed_outcome["reason"])

    def test_capture_follows_same_site_links_and_writes_a_clean_page_per_url(self):
        with TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "snapshot"
            result = self.capture_url(
                self.seed_url,
                output,
                allow_private=True,
                options=("--max-seconds", "10"),
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            story = output / "pages" / "stories" / "river.md"
            self.assertTrue(story.exists())
            self.assertEqual(story.read_text(encoding="utf-8"), "# River story\n\nRiver detail.\n")
            story_metadata = json.loads(
                (output / "pages" / "stories" / "river.metadata.json").read_text(encoding="utf-8")
            )
            self.assertEqual(
                story_metadata["source_url"],
                f"http://127.0.0.1:{self.server.server_port}/stories/river",
            )
            self.assertEqual(story_metadata["response_status"], 200)
            self.assertEqual(story_metadata["content_hash"], hashlib.sha256(STORY_PAGE).hexdigest())
            report = json.loads((output / "crawl-report.json").read_text(encoding="utf-8"))
            captured = [page for page in report["pages"] if page["status"] == "captured"]
            self.assertEqual(
                {page["url"] for page in captured},
                {
                    self.seed_url,
                    f"http://127.0.0.1:{self.server.server_port}/stories/river",
                    f"http://127.0.0.1:{self.server.server_port}/sitemap-only",
                },
            )
            sitemap = next(entry for entry in report["sitemaps"] if entry.get("discovered") == 1)
            self.assertEqual(sitemap["discovered"], 1)
            snapshot = json.loads((output / "snapshot.json").read_text(encoding="utf-8"))
            self.assertEqual(snapshot["time_limit_seconds"], 10)

    def test_javascript_rendered_content_is_saved_with_source_evidence(self):
        seed = f"http://127.0.0.1:{self.server.server_port}/javascript"
        with TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "snapshot"
            result = self.capture_url(seed, output, allow_private=True)

            self.assertEqual(result.returncode, 0, result.stderr)
            page = output / "pages" / "javascript.md"
            self.assertEqual(
                page.read_text(encoding="utf-8"),
                "# Rendered field report\n\nRiver levels are recovering.\n\n"
                "[Read the river story](/stories/river)\n\n[Image: Rendered river map]\n",
            )
            metadata = json.loads(
                (output / "pages" / "javascript.metadata.json").read_text(encoding="utf-8")
            )
            self.assertEqual(metadata["source_url"], seed)
            self.assertEqual(metadata["response_status"], 200)
            self.assertEqual(metadata["content_hash"], hashlib.sha256(JAVASCRIPT_PAGE).hexdigest())
            self.assertEqual(metadata["description"], "A report rendered for visitors")
            report = json.loads((output / "crawl-report.json").read_text(encoding="utf-8"))
            self.assertEqual(
                next(item for item in report["pages"] if item["url"] == seed)["status"],
                "captured",
            )
            assets = json.loads((output / "assets.json").read_text(encoding="utf-8"))
            self.assertTrue(any(asset["alt"] == "Rendered river map" for asset in assets))

    def test_javascript_links_obey_robots_boundary_and_page_limits(self):
        seed = f"http://127.0.0.1:{self.server.server_port}/javascript-policy"
        with TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "snapshot"
            result = self.capture_url(
                seed,
                output,
                allow_private=True,
                options=("--max-pages", "1", "--max-seconds", "10"),
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((output / "crawl-report.json").read_text(encoding="utf-8"))
            in_boundary = next(
                page for page in report["pages"] if page["url"].endswith("/stories/river")
            )
            robots_blocked = next(
                page for page in report["pages"] if page["url"].endswith("/disallowed/page")
            )
            outside = next(
                page for page in report["pages"] if "outside.example" in page["url"]
            )
            self.assertEqual(in_boundary["status"], "skipped")
            self.assertEqual(in_boundary["reason"], "page-count limit reached")
            self.assertEqual(robots_blocked["status"], "skipped")
            self.assertIn("robots.txt", robots_blocked["reason"])
            self.assertEqual(outside["status"], "skipped")
            self.assertIn("site boundary", outside["reason"])

    def test_javascript_rendering_with_no_readable_result_is_reported_as_failure(self):
        seed = f"http://127.0.0.1:{self.server.server_port}/javascript-empty"
        with TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "snapshot"
            result = self.capture_url(seed, output, allow_private=True)

            self.assertNotEqual(result.returncode, 0)
            report = json.loads((output / "crawl-report.json").read_text(encoding="utf-8"))
            failure = next(page for page in report["pages"] if page["url"] == seed)
            self.assertEqual(failure["status"], "failed")
            self.assertIn("after JavaScript rendering", failure["reason"])

    def test_javascript_rendering_replaces_partial_placeholder_content(self):
        seed = f"http://127.0.0.1:{self.server.server_port}/javascript-placeholder"
        with TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "snapshot"
            result = self.capture_url(seed, output, allow_private=True)

            self.assertEqual(result.returncode, 0, result.stderr)
            page = output / "pages" / "javascript-placeholder.md"
            content = page.read_text(encoding="utf-8")
            self.assertIn("# Complete habitat guide", content)
            self.assertNotIn("Please wait", content)

    def test_complete_static_content_does_not_require_browser_rendering(self):
        with TemporaryDirectory() as temp_dir:
            FixtureHandler.request_counts.clear()
            result = self.capture_url(
                f"http://127.0.0.1:{self.server.server_port}/stories/river",
                Path(temp_dir) / "snapshot",
                allow_private=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(FixtureHandler.request_counts["/stories/river"], 1)
            report = json.loads(
                (Path(temp_dir) / "snapshot" / "crawl-report.json").read_text(encoding="utf-8")
            )
            story = next(
                page for page in report["pages"] if page["url"].endswith("/stories/river")
            )
            self.assertEqual(story["extraction_flags"], [])

    def test_javascript_renderer_does_not_fetch_resources_outside_the_boundary(self):
        base = f"http://127.0.0.1:{self.server.server_port}"
        seed = f"{base}/scope/javascript-resource"
        with TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "snapshot"
            FixtureHandler.requested_paths.clear()
            result = self.capture_url(
                seed,
                output,
                allow_private=True,
                options=("--boundary", f"{base}/scope"),
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("/outside-script.js", FixtureHandler.requested_paths)
            report = json.loads((output / "crawl-report.json").read_text(encoding="utf-8"))
            failure = next(page for page in report["pages"] if page["url"] == seed)
            self.assertEqual(failure["status"], "failed")

    def test_page_and_link_depth_limits_are_reported(self):
        with TemporaryDirectory() as temp_dir:
            page_limited = Path(temp_dir) / "page-limited"
            result = self.capture_url(
                self.seed_url, page_limited, allow_private=True, options=("--max-pages", "1")
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((page_limited / "crawl-report.json").read_text(encoding="utf-8"))
            self.assertTrue(
                any(
                    page["status"] == "skipped" and page["reason"] == "page-count limit reached"
                    for page in report["pages"]
                )
            )

            depth_limited = Path(temp_dir) / "depth-limited"
            result = self.capture_url(
                self.seed_url, depth_limited, allow_private=True, options=("--max-depth", "0")
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((depth_limited / "crawl-report.json").read_text(encoding="utf-8"))
            self.assertTrue(
                any(
                    page["status"] == "skipped" and page["reason"] == "link-depth limit reached"
                    for page in report["pages"]
                )
            )

    def test_canonical_urls_deduplicate_but_meaningful_query_values_remain_distinct(self):
        seed = f"http://127.0.0.1:{self.server.server_port}/url-tests"
        with TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "snapshot"
            result = self.capture_url(seed, output, allow_private=True)

            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((output / "crawl-report.json").read_text(encoding="utf-8"))
            captured_urls = {
                page["url"] for page in report["pages"] if page["status"] == "captured"
            }
            self.assertIn(
                f"http://127.0.0.1:{self.server.server_port}/variant?edition=two", captured_urls
            )
            self.assertNotIn(
                f"http://127.0.0.1:{self.server.server_port}/variant?edition=one", captured_urls
            )
            self.assertTrue(
                any(
                    page["status"] == "skipped" and "duplicate canonical URL" in page["reason"]
                    for page in report["pages"]
                )
            )
            self.assertTrue(
                any(
                    page["status"] == "skipped" and page["reason"] == "duplicate normalized URL"
                    for page in report["pages"]
                )
            )

    def test_inaccessible_disallowed_and_oversized_items_have_inspectable_outcomes(self):
        seed = f"http://127.0.0.1:{self.server.server_port}/failures"
        with TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "snapshot"
            result = self.capture_url(
                seed,
                output,
                allow_private=True,
                options=("--max-asset-bytes", "10"),
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((output / "crawl-report.json").read_text(encoding="utf-8"))
            private_page = next(
                page for page in report["pages"] if page["url"].endswith("/private")
            )
            blocked_page = next(
                page for page in report["pages"] if page["url"].endswith("/disallowed/page")
            )
            outside_page = next(
                page for page in report["pages"] if "outside.example" in page["url"]
            )
            asset = next(
                asset for asset in report["assets"] if asset["url"].endswith("/assets/map.png")
            )
            self.assertEqual(private_page["status"], "failed")
            self.assertIn("inaccessible (HTTP 401)", private_page["reason"])
            self.assertEqual(blocked_page["status"], "skipped")
            self.assertIn("robots.txt", blocked_page["reason"])
            self.assertEqual(outside_page["status"], "skipped")
            self.assertIn("site boundary", outside_page["reason"])
            self.assertEqual(asset["status"], "failed")
            self.assertIn("byte page limit", asset["reason"])

    def test_crawl_report_flags_likely_incomplete_or_cluttered_clean_pages(self):
        base = f"http://127.0.0.1:{self.server.server_port}"
        with TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "snapshot"
            result = self.capture_url(
                f"{base}/incomplete",
                output,
                allow_private=True,
                options=("--boundary", f"{base}/"),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((output / "crawl-report.json").read_text(encoding="utf-8"))
            page = next(item for item in report["pages"] if item["url"].endswith("/incomplete"))
            self.assertTrue(
                any("very little readable text" in flag for flag in page["extraction_flags"])
            )

            cluttered = Path(temp_dir) / "cluttered"
            result = self.capture_url(
                f"{base}/cluttered",
                cluttered,
                allow_private=True,
                options=("--boundary", f"{base}/"),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((cluttered / "crawl-report.json").read_text(encoding="utf-8"))
            page = next(item for item in report["pages"] if item["url"].endswith("/cluttered"))
            self.assertTrue(any("dominated by links" in flag for flag in page["extraction_flags"]))

    def test_configured_path_boundary_includes_descendants_but_excludes_siblings(self):
        base = f"http://127.0.0.1:{self.server.server_port}"
        with TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "snapshot"
            result = self.capture_url(
                f"{base}/scope",
                output,
                allow_private=True,
                options=("--boundary", f"{base}/scope"),
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((output / "crawl-report.json").read_text(encoding="utf-8"))
            captured = {page["url"] for page in report["pages"] if page["status"] == "captured"}
            self.assertIn(f"{base}/scope/inside", captured)
            self.assertNotIn(f"{base}/outside", captured)
            outside = next(page for page in report["pages"] if page["url"] == f"{base}/outside")
            self.assertEqual(outside["status"], "skipped")
            self.assertIn("site boundary", outside["reason"])
            redirected = next(
                page for page in report["pages"] if page["url"] == f"{base}/scope/redirect"
            )
            self.assertEqual(redirected["status"], "failed")
            self.assertIn("redirect leaves", redirected["reason"])


if __name__ == "__main__":
    unittest.main()
