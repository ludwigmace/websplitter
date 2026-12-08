import io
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

            def generate(_snapshot, model, *, provider):
                events.append(("generate", provider, callable(model)))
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
            [("generate", "OpenCode configured model provider", True)],
        )
        self.assertIn(str(destination), output.getvalue())


if __name__ == "__main__":
    unittest.main()
