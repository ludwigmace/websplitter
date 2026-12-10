import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from websplitter.cli import main


class SummaryCliTests(unittest.TestCase):
    def test_summarize_discloses_configured_provider_processing_before_generation(self):
        with TemporaryDirectory() as temp_dir:
            snapshot = Path(temp_dir) / "snapshot"
            destination = snapshot / "page-summaries.json"
            output = io.StringIO()
            events = []

            def generate(_snapshot, model, *, provider):
                events.append(("generate", provider, callable(model)))
                return destination

            with (
                patch("websplitter.cli.OpenCodeModel", return_value=lambda _prompt: "{}"),
                patch("websplitter.cli.generate_page_summaries", side_effect=generate),
                redirect_stdout(output),
            ):
                result = main(["summarize", str(snapshot)])

        self.assertEqual(result, 0)
        self.assertIn("Crawled content may be sent", output.getvalue())
        self.assertIn("not guaranteed to be local-only", output.getvalue())
        self.assertEqual(
            events,
            [("generate", "OpenCode configured model provider", True)],
        )
        self.assertIn(str(destination), output.getvalue())


class ProposalCliTests(unittest.TestCase):
    def test_propose_discloses_provider_processing_before_generation(self):
        with TemporaryDirectory() as temp_dir:
            snapshot = Path(temp_dir) / "snapshot"
            destination = snapshot / "site-proposals.json"
            output = io.StringIO()
            events = []

            def generate(_snapshot, model, *, provider, max_subsites):
                events.append(("generate", provider, callable(model), max_subsites))
                return destination

            with (
                patch("websplitter.cli.OpenCodeModel", return_value=lambda _prompt: "{}"),
                patch("websplitter.cli.generate_site_proposals", side_effect=generate),
                redirect_stdout(output),
            ):
                result = main(["propose", str(snapshot)])

        self.assertEqual(result, 0)
        self.assertIn("Crawled content may be sent", output.getvalue())
        self.assertIn("not guaranteed to be local-only", output.getvalue())
        self.assertEqual(
            events,
            [("generate", "OpenCode configured model provider", True, 6)],
        )
        self.assertIn(str(destination), output.getvalue())

    def test_propose_accepts_and_forwards_a_maximum_subsite_count(self):
        with TemporaryDirectory() as temp_dir:
            snapshot = Path(temp_dir) / "snapshot"
            destination = snapshot / "site-proposals.json"
            events = []

            def generate(_snapshot, model, *, provider, max_subsites):
                events.append((provider, callable(model), max_subsites))
                return destination

            with (
                patch("websplitter.cli.OpenCodeModel", return_value=lambda _prompt: "{}"),
                patch("websplitter.cli.generate_site_proposals", side_effect=generate),
                redirect_stdout(io.StringIO()),
            ):
                result = main(["propose", str(snapshot), "--max-subsites", "4"])

        self.assertEqual(result, 0)
        self.assertEqual(events, [("OpenCode configured model provider", True, 4)])

    def test_approve_selects_proposals_and_leaves_other_proposals_unapproved(self):
        with TemporaryDirectory() as temp_dir:
            snapshot = Path(temp_dir)
            artifact = snapshot / "site-proposals.json"
            artifact.write_text(
                json.dumps(
                    {
                        "proposals": [
                            {
                                "id": "habitat",
                                "name": "Habitat restoration",
                                "purpose": {"text": "Developer-edited purpose."},
                            },
                            {
                                "id": "streams",
                                "name": "Stream access",
                                "approval": {"status": "approved"},
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            output = io.StringIO()

            with redirect_stdout(output):
                result = main(["approve", str(snapshot), "habitat"])

            saved = json.loads(artifact.read_text(encoding="utf-8"))

        self.assertEqual(result, 0)
        self.assertEqual(
            [proposal["approval"]["status"] for proposal in saved["proposals"]],
            ["approved", "unapproved"],
        )
        self.assertEqual(
            saved["proposals"][0]["purpose"]["text"],
            "Developer-edited purpose.",
        )
        self.assertIn("Approved Site Proposal: habitat", output.getvalue())
        self.assertIn("Unapproved Site Proposal: streams", output.getvalue())

    def test_review_displays_proposal_details_and_approval_status(self):
        with TemporaryDirectory() as temp_dir:
            snapshot = Path(temp_dir)
            (snapshot / "site-proposals.json").write_text(
                json.dumps(
                    {
                        "proposals": [
                            {
                                "id": "habitat",
                                "name": "Habitat restoration",
                                "approval": {"status": "approved"},
                                "organizing_lens": {
                                    "kind": "topic",
                                    "description": "Group habitat guidance together.",
                                },
                                "purpose": {"text": "Help readers restore wetlands."},
                                "navigation": [
                                    {"label": "Restoration", "pages": ["pages/river.md"]}
                                ],
                            }
                        ],
                        "issues": ["Inspect one extraction warning."],
                    }
                ),
                encoding="utf-8",
            )
            output = io.StringIO()

            with redirect_stdout(output):
                result = main(["review", str(snapshot)])

        self.assertEqual(result, 0)
        self.assertIn("habitat — Habitat restoration [approved]", output.getvalue())
        self.assertIn("Organizing lens: topic — Group habitat guidance together.", output.getvalue())
        self.assertIn("Help readers restore wetlands.", output.getvalue())
        self.assertIn("Navigation: Restoration → pages/river.md", output.getvalue())
        self.assertIn("Inspect one extraction warning.", output.getvalue())


if __name__ == "__main__":
    unittest.main()
