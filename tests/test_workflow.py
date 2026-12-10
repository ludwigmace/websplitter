import io
import json
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

from websplitter.cli import main

SKILL_BODY = """## Purpose
Explain source-backed habitat restoration guidance.

## Audience
People seeking habitat restoration information.

## Scope
Use the approved proposal and its Clean Pages.

## Exclusions
Do not provide visual design or frontend implementation.

## Content types
Source-backed informational pages.

## Organization
Follow the approved Site Proposal.

## Terminology
Use the terms recorded in the source.

## Evidence sources
Consult the linked Clean Pages and cite their evidence.

## Task guidance
- Understand: explain the source-backed purpose.
- Classify: use the proposal's content types.
- Answer: cite supporting evidence.
- Author: write only source-supported content.

## Uncertainty rules
Say when the available sources do not establish an answer.
"""


class ControlledSourceSite(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlsplit(self.path)
        path = parsed.path
        if path == "/robots.txt":
            body, status, content_type = (
                b"User-agent: *\nDisallow: /scope/robots-blocked\n",
                200,
                "text/plain",
            )
        elif path == "/scope/":
            body, status, content_type = (
                b"""<!doctype html><html><head><title>Habitat Field Guide</title>
<meta name="author" content="Morgan Field">
<meta name="description" content="Field observations about habitat restoration">
<meta name="keywords" content="habitat, restoration"></head><body>
<nav>Global navigation</nav><main><article><h1>Habitat Field Guide</h1>
<p>Restore wetland habitats with native plants.</p>
<a href="/scope/static">Static field notes</a>
<a href="/scope/javascript">Rendered field notes</a>
<a href="/scope/alias?edition=one">Canonical alias</a>
<a href="/scope/variant?edition=one">Edition one</a>
<a href="/scope/variant?edition=two">Edition two</a>
<a href="/scope/variant?edition=two&utm_source=mail">Edition two</a>
<a href="/scope/robots-blocked">Robots-restricted page</a>
<a href="/scope/private">Inaccessible page</a>
<a href="/outside">Out of boundary</a>
<img src="/scope/assets/map.png" alt="Wetland restoration map">
</article></main><footer>Global footer</footer></body></html>""",
                200,
                "text/html",
            )
        elif path == "/scope/static":
            body, status, content_type = (
                (
                    b"<html><body><main><article><h1>Static Field Notes</h1>"
                    b"<p>Native sedges shelter wetland birds.</p></article></main></body></html>"
                ),
                200,
                "text/html",
            )
        elif path == "/scope/javascript":
            body, status, content_type = (
                b"""<!doctype html><html><body><main id="content"></main><script>
document.querySelector("#content").innerHTML =
  '<article><h1>Rendered Field Notes</h1>' +
  '<p>Seasonal flooding supports wetland plants.</p></article>';
</script></body></html>""",
                200,
                "text/html",
            )
        elif path == "/scope/alias":
            body, status, content_type = (
                (
                    b'<html><head><title>Alias</title><link rel="canonical" '
                    b'href="/scope/variant?edition=one"></head><body><main><article>'
                    b"<h1>Alias page</h1><p>Canonical field notes.</p></article></main></body></html>"
                ),
                200,
                "text/html",
            )
        elif path == "/scope/variant":
            edition = parsed.query.split("&", 1)[0].split("=", 1)[-1]
            body, status, content_type = (
                f"<html><body><main><article><h1>Edition {edition}</h1>"
                f"<p>Field notes for edition {edition}.</p></article></main></body></html>".encode(),
                200,
                "text/html",
            )
        elif path == "/scope/robots-blocked":
            body, status, content_type = b"Should not be fetched", 200, "text/html"
        elif path == "/scope/private":
            body, status, content_type = b"Authentication required", 401, "text/html"
        elif path == "/scope/assets/map.png":
            body, status, content_type = b"\x89PNG\r\n\x1a\nfixture-map", 200, "image/png"
        elif path == "/outside":
            body, status, content_type = b"Out of boundary", 200, "text/html"
        else:
            body, status, content_type = b"Not found", 404, "text/plain"

        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def _json_after(prompt: str, marker: str):
    return json.loads(prompt.split(marker, 1)[1])


class WorkflowAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), ControlledSourceSite)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def invoke(self, arguments, *, expected=0):
        output = io.StringIO()
        errors = io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            result = main(arguments)
        self.assertEqual(result, expected, errors.getvalue())
        return output.getvalue(), errors.getvalue()

    def test_recapturing_an_output_creates_a_new_snapshot_and_preserves_the_previous_one(self):
        with TemporaryDirectory() as temp_dir:
            snapshot = Path(temp_dir) / "run"
            arguments = [
                "capture",
                f"{self.base_url}/scope/",
                "--output",
                str(snapshot),
                "--boundary",
                f"{self.base_url}/scope",
                "--allow-private",
                "--max-seconds",
                "20",
            ]
            self.invoke(arguments)
            first = json.loads((snapshot / "snapshot.json").read_text(encoding="utf-8"))

            self.invoke(arguments)
            second = json.loads((snapshot / "snapshot.json").read_text(encoding="utf-8"))

            self.assertNotEqual(first["snapshot_id"], second["snapshot_id"])
            preserved = snapshot / "history" / first["snapshot_id"] / "snapshot.json"
            self.assertTrue(preserved.is_file())
            self.assertEqual(
                json.loads(preserved.read_text(encoding="utf-8"))["snapshot_id"],
                first["snapshot_id"],
            )

    def test_multiple_seed_urls_share_one_bounded_deduplicated_snapshot(self):
        with TemporaryDirectory() as temp_dir:
            snapshot = Path(temp_dir) / "run"
            self.invoke(
                [
                    "capture",
                    f"{self.base_url}/scope/",
                    f"{self.base_url}/scope/static",
                    "--output",
                    str(snapshot),
                    "--boundary",
                    f"{self.base_url}/scope",
                    "--allow-private",
                    "--max-seconds",
                    "20",
                ]
            )

            manifest = json.loads((snapshot / "snapshot.json").read_text(encoding="utf-8"))
            report = json.loads((snapshot / "crawl-report.json").read_text(encoding="utf-8"))
            captured = [page for page in report["pages"] if page["status"] == "captured"]
            urls = [page["url"] for page in captured]
            self.assertEqual(
                manifest["source_urls"],
                [f"{self.base_url}/scope/", f"{self.base_url}/scope/static"],
            )
            self.assertEqual(manifest["source_url"], f"{self.base_url}/scope/")
            self.assertEqual(urls.count(f"{self.base_url}/scope/static"), 1)
            self.assertTrue((snapshot / "pages" / "scope.md").is_file())
            self.assertTrue((snapshot / "pages" / "scope" / "static.md").is_file())
            outside_seed = self.invoke(
                [
                    "capture",
                    f"{self.base_url}/scope/",
                    f"{self.base_url}/outside",
                    "--output",
                    str(Path(temp_dir) / "invalid"),
                    "--boundary",
                    f"{self.base_url}/scope",
                    "--allow-private",
                ],
                expected=1,
            )
            self.assertIn("boundary must include every seed", outside_seed[1])

            partial = Path(temp_dir) / "partial"
            self.invoke(
                [
                    "capture",
                    f"{self.base_url}/scope/private",
                    f"{self.base_url}/scope/static",
                    "--output",
                    str(partial),
                    "--boundary",
                    f"{self.base_url}/scope",
                    "--allow-private",
                    "--max-seconds",
                    "20",
                ]
            )
            partial_manifest = json.loads(
                (partial / "snapshot.json").read_text(encoding="utf-8")
            )
            partial_report = json.loads(
                (partial / "crawl-report.json").read_text(encoding="utf-8")
            )
            self.assertNotIn("response_status", partial_manifest)
            self.assertEqual(
                partial_manifest["source_urls"],
                [
                    f"{self.base_url}/scope/private",
                    f"{self.base_url}/scope/static",
                ],
            )
            self.assertTrue(
                any(
                    page["status"] == "captured" and page["url"].endswith("/scope/static")
                    for page in partial_report["pages"]
                )
            )

    def test_controlled_source_site_can_complete_reviewed_workflow(self):
        with TemporaryDirectory() as temp_dir:
            snapshot = Path(temp_dir) / "run"
            seed_url = f"{self.base_url}/scope/"
            self.invoke(
                [
                    "capture",
                    seed_url,
                    "--output",
                    str(snapshot),
                    "--boundary",
                    f"{self.base_url}/scope",
                    "--allow-private",
                    "--max-seconds",
                    "20",
                ]
            )

            crawl_report = json.loads((snapshot / "crawl-report.json").read_text(encoding="utf-8"))
            statuses = {urlsplit(page["url"]).path: page for page in crawl_report["pages"]}
            self.assertEqual(statuses["/scope/"]["status"], "captured")
            self.assertEqual(statuses["/scope/static"]["status"], "captured")
            self.assertEqual(statuses["/scope/javascript"]["status"], "captured")
            self.assertEqual(statuses["/scope/private"]["status"], "failed")
            self.assertIn("inaccessible (HTTP 401)", statuses["/scope/private"]["reason"])
            self.assertEqual(statuses["/scope/robots-blocked"]["status"], "skipped")
            self.assertIn("robots.txt", statuses["/scope/robots-blocked"]["reason"])
            outside = statuses["/outside"]
            self.assertEqual(outside["status"], "skipped")
            self.assertIn("site boundary", outside["reason"])
            captured_urls = {
                page["url"] for page in crawl_report["pages"] if page["status"] == "captured"
            }
            self.assertIn(f"{self.base_url}/scope/variant?edition=two", captured_urls)
            self.assertNotIn(
                f"{self.base_url}/scope/variant?edition=two&utm_source=mail",
                captured_urls,
            )
            self.assertTrue(
                any(
                    page["status"] == "skipped"
                    and page["reason"]
                    == "duplicate canonical URL: " + f"{self.base_url}/scope/alias?edition=one"
                    for page in crawl_report["pages"]
                )
            )
            self.assertTrue(
                any(
                    page["status"] == "skipped"
                    and page["reason"] == "duplicate normalized URL"
                    and "utm_source=mail" in page["url"]
                    for page in crawl_report["pages"]
                )
            )
            seed_record = next(page for page in crawl_report["pages"] if page["url"] == seed_url)
            seed_page_path = snapshot / seed_record["path"]
            clean_page = seed_page_path.read_text(encoding="utf-8")
            self.assertIn("Restore wetland habitats", clean_page)
            self.assertNotIn("Global navigation", clean_page)
            for path, phrase in (
                ("/scope/static", "Native sedges shelter wetland birds."),
                ("/scope/javascript", "Seasonal flooding supports wetland plants."),
            ):
                page_record = next(
                    page
                    for page in crawl_report["pages"]
                    if urlsplit(page["url"]).path == path and page["status"] == "captured"
                )
                self.assertIn(phrase, (snapshot / page_record["path"]).read_text(encoding="utf-8"))
            metadata = json.loads(
                seed_page_path.with_name(f"{seed_page_path.stem}.metadata.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(metadata["author"], "Morgan Field")
            self.assertEqual(
                metadata["description"], "Field observations about habitat restoration"
            )
            self.assertEqual(metadata["tags"], ["habitat", "restoration"])
            assets = json.loads((snapshot / "assets.json").read_text(encoding="utf-8"))
            self.assertEqual(assets[0]["alt"], "Wetland restoration map")
            self.assertEqual(
                (snapshot / assets[0]["path"]).read_bytes(), b"\x89PNG\r\n\x1a\nfixture-map"
            )

            def summary_model(prompt):
                context = _json_after(prompt, "Evidence context:\n")
                evidence = context["evidence"]
                page_evidence = next(item for item in evidence if item["source"] == "Clean Page")
                evidence_id = page_evidence["id"]
                return json.dumps(
                    {
                        "summary": {
                            "text": page_evidence["text"].lstrip("# ").strip()[:100],
                            "evidence": [evidence_id],
                        },
                        "observations": {
                            "topic": {"value": "Wetland habitat", "evidence": [evidence_id]},
                            "audience": {"value": "Field readers", "evidence": [evidence_id]},
                            "page_type": {"value": "Field notes", "evidence": [evidence_id]},
                            "tasks": [],
                            "named_entities": [],
                        },
                    }
                )

            def proposal_model(prompt):
                if prompt.startswith("Discover one coordinated set"):
                    data = _json_after(prompt, "Page Summary catalog:\n")
                    citations = [
                        {
                            "clean_page": page["clean_page"],
                            "page_summary_fields": ["summary", "observations.topic"],
                            "source_evidence": list(
                                dict.fromkeys(
                                    page["summary"]["evidence"]
                                    + page["observations"]["topic"]["evidence"]
                                )
                            ),
                        }
                        for page in data
                    ]
                    claim = {
                        "text": "Group source pages about wetland habitat.",
                        "citations": citations,
                    }
                    return json.dumps(
                        {
                            "subsites": [
                                {
                                    "id": "wetland-guidance",
                                    "name": "Wetland Guidance",
                                    "organizing_lens": {
                                        "kind": "topic",
                                        "description": "Wetland habitat guidance",
                                        "citations": citations,
                                    },
                                    "purpose": claim,
                                    "audience": claim,
                                    "rationale": claim,
                                    "tradeoffs": claim,
                                }
                            ]
                        }
                    )
                if prompt.startswith("Assign every submitted"):
                    data = _json_after(prompt, "Page Summary batch:\n")
                    return json.dumps(
                        {
                            "assignments": [
                                {
                                    "clean_page": page["clean_page"],
                                    "subsite_id": "wetland-guidance",
                                    "reason": {
                                        "text": "The page documents wetland field work.",
                                        "citations": [
                                            {
                                                "clean_page": page["clean_page"],
                                                "page_summary_fields": [
                                                    "summary",
                                                    "observations.topic",
                                                ],
                                                "source_evidence": list(
                                                    dict.fromkeys(
                                                        page["summary"]["evidence"]
                                                        + page["observations"]["topic"][
                                                            "evidence"
                                                        ]
                                                    )
                                                ),
                                            }
                                        ],
                                    },
                                    "overlap_explanation": None,
                                    "citations": [
                                        {
                                            "clean_page": page["clean_page"],
                                            "page_summary_fields": [
                                                "summary",
                                                "observations.topic",
                                            ],
                                            "source_evidence": list(
                                                dict.fromkeys(
                                                    page["summary"]["evidence"]
                                                    + page["observations"]["topic"]["evidence"]
                                                )
                                            ),
                                        }
                                    ],
                                }
                                for page in data
                            ]
                        }
                    )
                data = _json_after(prompt, "Assigned Page Summary batch:\n")
                citations = [
                    {
                        "clean_page": page["clean_page"],
                        "page_summary_fields": ["summary", "observations.topic"],
                        "source_evidence": list(
                            dict.fromkeys(
                                page["summary"]["evidence"]
                                + page["observations"]["topic"]["evidence"]
                            )
                        ),
                    }
                    for page in data
                ]
                return json.dumps(
                    {
                        "navigation": [
                            {
                                "label": "Field notes",
                                "pages": [page["clean_page"] for page in data],
                                "rationale": {
                                    "text": "Start with the field notes.",
                                    "citations": citations,
                                },
                            }
                        ]
                    }
                )

            with patch(
                "websplitter.cli.OpenCodeModel", side_effect=lambda *args, **kwargs: summary_model
            ):
                output, _ = self.invoke(["summarize", str(snapshot)])
            self.assertIn("not guaranteed to be local-only", output)
            summaries = json.loads((snapshot / "page-summaries.json").read_text(encoding="utf-8"))
            self.assertEqual(len(summaries["pages"]), len(captured_urls))
            self.assertEqual(
                summaries["provenance"]["snapshot_id"],
                json.loads((snapshot / "snapshot.json").read_text(encoding="utf-8"))[
                    "snapshot_id"
                ],
            )
            self.assertIn("pages/scope.md", summaries["provenance"]["inputs"])
            self.assertEqual(
                summaries["processing"]["provider"],
                "OpenCode configured model provider",
            )
            for page in summaries["pages"]:
                markdown = (snapshot / page["clean_page"]).read_text(encoding="utf-8")
                self.assertTrue(page["summary"]["evidence"])
                for evidence_id in page["summary"]["evidence"]:
                    line = int(evidence_id.rsplit("#L", 1)[1])
                    self.assertTrue(markdown.splitlines()[line - 1].strip())

            with patch(
                "websplitter.cli.OpenCodeModel", side_effect=lambda *args, **kwargs: proposal_model
            ):
                output, _ = self.invoke(["propose", str(snapshot)])
            self.assertIn("Crawled content may be sent", output)
            proposals = json.loads((snapshot / "site-proposals.json").read_text(encoding="utf-8"))
            self.assertEqual(
                proposals["provenance"]["snapshot_id"],
                json.loads((snapshot / "snapshot.json").read_text(encoding="utf-8"))[
                    "snapshot_id"
                ],
            )
            self.assertIn("page-summaries.json", proposals["provenance"]["inputs"])
            proposal = proposals["proposals"][0]
            self.assertEqual(proposal["approval"]["status"], "unapproved")
            self.assertEqual(len(proposal["pages"]), len(captured_urls))
            for citation in proposal["purpose"]["citations"]:
                self.assertTrue(citation["source_evidence"])
                page_summary = next(
                    page
                    for page in summaries["pages"]
                    if page["clean_page"] == citation["clean_page"]
                )
                supported_ids = set(
                    page_summary["summary"]["evidence"]
                    + page_summary["observations"]["topic"]["evidence"]
                )
                self.assertTrue(set(citation["source_evidence"]) <= supported_ids)

            self.invoke(["skill", str(snapshot), "wetland-guidance"], expected=1)
            self.assertFalse((snapshot / ".opencode" / "skills").exists())
            self.invoke(["approve", str(snapshot), "wetland-guidance"])
            self.assertEqual(
                json.loads((snapshot / "site-proposals.json").read_text(encoding="utf-8"))[
                    "proposals"
                ][0]["approval"]["status"],
                "approved",
            )
            with patch("websplitter.cli.OpenCodeModel", return_value=lambda _prompt: SKILL_BODY):
                self.invoke(["skill", str(snapshot), "wetland-guidance"])
            skill_dir = snapshot / ".opencode" / "skills" / "wetland-guidance"
            skill_path = skill_dir / "SKILL.md"
            skill_provenance = json.loads(
                (skill_dir / "provenance.json").read_text(encoding="utf-8")
            )
            self.assertEqual(
                skill_provenance["snapshot_id"],
                json.loads((snapshot / "snapshot.json").read_text(encoding="utf-8"))[
                    "snapshot_id"
                ],
            )
            self.assertIn("site-proposals.json", skill_provenance["inputs"])
            references = (skill_dir / "references" / "sources.md").read_text(encoding="utf-8")
            self.assertTrue(skill_path.is_file())
            self.assertIn("http://127.0.0.1", references)
            self.assertIn("page:", references)
            self.assertIn("asset:", references)
            for link in (
                line.split("](", 1)[1].split(")", 1)[0]
                for line in references.splitlines()
                if "- Clean Page: [" in line
            ):
                self.assertTrue((skill_dir / link).resolve().is_file(), link)
            self.assertIn("not guaranteed to be local-only", skill_path.read_text(encoding="utf-8"))

            evidence_id = summaries["pages"][0]["summary"]["evidence"][0]
            generated_cases = {
                "cases": [
                    {
                        "id": category,
                        "category": category,
                        "task": f"Check {category} for wetland guidance.",
                        "expected_points": [
                            {
                                "point": "Ground this behavior in the source.",
                                "clean_page": summaries["pages"][0]["clean_page"],
                                "evidence_ids": [evidence_id],
                            }
                        ],
                    }
                    for category in ("scope", "terminology", "source_grounding", "unknowns")
                ]
            }
            with patch(
                "websplitter.cli.OpenCodeModel",
                return_value=lambda _prompt: json.dumps(generated_cases),
            ):
                self.invoke(["skill-tests", str(snapshot), "wetland-guidance"])
            test_artifact = skill_dir / "tests.json"
            cases = json.loads(test_artifact.read_text(encoding="utf-8"))
            self.assertEqual(cases["approval"]["status"], "unapproved")
            self.invoke(["skill-approve", str(snapshot), "wetland-guidance"], expected=1)

            def answer_and_judge(prompt):
                if '"answer":"your answer"' in prompt:
                    return json.dumps(
                        {
                            "answer": "The source describes wetland habitats.",
                            "evidence_ids": [evidence_id],
                        }
                    )
                return json.dumps({"passed": True, "findings": []})

            with patch("websplitter.cli.OpenCodeModel", return_value=answer_and_judge):
                self.invoke(["skill-test", str(snapshot), "wetland-guidance"])
            execution = json.loads(test_artifact.read_text(encoding="utf-8"))
            self.assertEqual(execution["execution"]["status"], "passed")
            self.assertEqual(execution["approval"]["status"], "unapproved")
            self.invoke(["skill-approve", str(snapshot), "wetland-guidance"])
            approved_tests = json.loads(test_artifact.read_text(encoding="utf-8"))
            self.assertEqual(approved_tests["approval"]["status"], "approved")

            workflow = (
                Path(__file__).parent.parent
                / ".opencode"
                / "skills"
                / "website-content-reorganization"
                / "SKILL.md"
            )
            self.assertTrue(workflow.is_file(), "the top-level OpenCode workflow skill is missing")
            guide = workflow.read_text(encoding="utf-8")
            for instruction in (
                "capture",
                "summarize",
                "propose",
                "approve",
                "skill-tests",
                "skill-test",
                "skill-approve",
            ):
                self.assertIn(instruction, guide)
            self.assertIn("not guaranteed to be local-only", " ".join(guide.split()))

            summaries["pages"][0]["summary"]["text"] += " Human edit."
            (snapshot / "page-summaries.json").write_text(
                json.dumps(summaries, indent=2), encoding="utf-8"
            )
            output, _ = self.invoke(["review", str(snapshot)])
            self.assertIn("Site Proposals: stale", output)
            output, _ = self.invoke(["skill-review", str(snapshot), "wetland-guidance"])
            self.assertIn("Content Skill is stale", output)
            self.invoke(["approve", str(snapshot), "wetland-guidance"], expected=1)
            self.invoke(["skill", str(snapshot), "wetland-guidance"], expected=1)

            with patch(
                "websplitter.cli.OpenCodeModel",
                side_effect=lambda *args, **kwargs: proposal_model,
            ):
                self.invoke(["propose", str(snapshot)])
            old_proposals = list(
                (snapshot / "history" / "revisions" / "site-proposals").glob(
                    "*/site-proposals.json"
                )
            )
            self.assertTrue(
                any(
                    json.loads(path.read_text(encoding="utf-8"))["proposals"][0]["approval"][
                        "status"
                    ]
                    == "approved"
                    for path in old_proposals
                )
            )
            self.assertEqual(
                json.loads((snapshot / "site-proposals.json").read_text(encoding="utf-8"))[
                    "proposals"
                ][0]["approval"]["status"],
                "unapproved",
            )

            self.invoke(["approve", str(snapshot), "wetland-guidance"])
            with patch("websplitter.cli.OpenCodeModel", return_value=lambda _prompt: SKILL_BODY):
                self.invoke(["skill", str(snapshot), "wetland-guidance"])
            old_skills = list(
                (snapshot / "history" / "revisions" / "skills" / "wetland-guidance").glob(
                    "*/wetland-guidance"
                )
            )
            self.assertTrue(old_skills)
            prior_tests = json.loads((old_skills[0] / "tests.json").read_text(encoding="utf-8"))
            self.assertEqual(prior_tests["approval"]["status"], "approved")

            current_proposals = json.loads(
                (snapshot / "site-proposals.json").read_text(encoding="utf-8")
            )
            current_proposals["proposals"][0]["name"] += " revised"
            (snapshot / "site-proposals.json").write_text(
                json.dumps(current_proposals, indent=2), encoding="utf-8"
            )
            output, _ = self.invoke(["review", str(snapshot)])
            self.assertIn("Site Proposals: current", output)
            output, _ = self.invoke(["skill-review", str(snapshot), "wetland-guidance"])
            self.assertIn("Content Skill is stale", output)
            self.invoke(["skill-approve", str(snapshot), "wetland-guidance"], expected=1)

            seed_page_path.write_text(clean_page + "\nDeveloper source edit.\n", encoding="utf-8")
            output, _ = self.invoke(["review", str(snapshot)])
            self.assertIn("Site Proposals: stale", output)
            self.invoke(["propose", str(snapshot)], expected=1)
            with patch(
                "websplitter.cli.OpenCodeModel", side_effect=lambda *args, **kwargs: summary_model
            ):
                self.invoke(["summarize", str(snapshot)])
            self.assertTrue(
                list(
                    (snapshot / "history" / "revisions" / "page-summaries").glob(
                        "*/page-summaries.json"
                    )
                )
            )
            output, _ = self.invoke(["review", str(snapshot)])
            self.assertIn("Site Proposals: stale", output)
            with patch(
                "websplitter.cli.OpenCodeModel",
                side_effect=lambda *args, **kwargs: proposal_model,
            ):
                self.invoke(["propose", str(snapshot)])
            output, _ = self.invoke(["review", str(snapshot)])
            self.assertIn("Site Proposals: current", output)


if __name__ == "__main__":
    unittest.main()
