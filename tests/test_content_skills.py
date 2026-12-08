import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from websplitter.cli import main

SKILL_BODY = """## Purpose
Help readers restore wetlands.

## Audience
People seeking wetland restoration guidance.

## Scope
Explain source-supported habitat restoration content.

## Exclusions
Do not provide visual design or frontend implementation.

## Content types
Guides and practical advice.

## Organization
Follow the restoration topic and the approved proposal's navigation outline.

## Terminology
Use the source's term “wetland habitat.”

## Evidence sources
Consult the source references before making factual claims.

## Task guidance
- Understand: summarize the source-backed purpose.
- Classify: use the content types and organization above.
- Answer: cite supporting source evidence.
- Author: draft only content supported by the sources.

## Uncertainty rules
When evidence is absent or ambiguous, say what is unknown and do not guess.
"""


class ContentSkillCliTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.snapshot = Path(self.temp_dir.name)
        (self.snapshot / "pages").mkdir()
        (self.snapshot / "pages" / "river.md").write_text(
            "# River restoration\n\nProtect wetland habitats.\n", encoding="utf-8"
        )
        (self.snapshot / "pages" / "river.metadata.json").write_text(
            json.dumps({"source_url": "https://example.test/river"}), encoding="utf-8"
        )
        (self.snapshot / "snapshot.json").write_text("{}", encoding="utf-8")
        self.evidence_id = "page:https://example.test/river#L3"
        (self.snapshot / "page-summaries.json").write_text(
            json.dumps(
                {
                    "pages": [
                        {
                            "clean_page": "pages/river.md",
                            "source_url": "https://example.test/river",
                            "summary": {
                                "text": "Guidance on restoring wetland habitat.",
                                "evidence": [self.evidence_id],
                            },
                            "observations": {
                                "topic": {
                                    "value": "Wetland restoration",
                                    "evidence": [self.evidence_id],
                                }
                            },
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        (self.snapshot / "site-proposals.json").write_text(
            json.dumps(
                {
                    "proposals": [
                        {
                            "id": "habitat",
                            "name": "Habitat restoration",
                            "approval": {"status": "approved"},
                            "purpose": {
                                "text": "Help readers restore wetlands.",
                                "citations": [
                                    {
                                        "clean_page": "pages/river.md",
                                        "source_evidence": [self.evidence_id],
                                    }
                                ],
                            },
                            "audience": {"text": "People seeking restoration guidance."},
                            "pages": [{"clean_page": "pages/river.md"}],
                            "navigation": [{"label": "Restoration", "pages": ["pages/river.md"]}],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )

    def test_approved_proposal_creates_a_referenced_content_skill(self):
        prompts = []
        output = io.StringIO()

        def model(prompt):
            prompts.append(prompt)
            return SKILL_BODY

        with (
            patch("websplitter.cli.OpenCodeModel", return_value=model),
            redirect_stdout(output),
        ):
            result = main(["skill", str(self.snapshot), "habitat"])

        skill_dir = self.snapshot / ".opencode" / "skills" / "habitat"
        instructions = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        source_references = (skill_dir / "references" / "sources.md").read_text(
            encoding="utf-8"
        )

        self.assertEqual(result, 0)
        self.assertIn('name: "habitat"', instructions)
        self.assertIn("Help readers restore wetlands.", instructions)
        for heading in (
            "Purpose",
            "Audience",
            "Scope",
            "Exclusions",
            "Content types",
            "Organization",
            "Terminology",
            "Evidence sources",
            "Task guidance",
            "Uncertainty rules",
        ):
            self.assertIn(f"## {heading}", instructions)
        for task in ("Understand:", "Classify:", "Answer:", "Author:"):
            self.assertIn(task, instructions)
        self.assertIn("Do not provide visual design or frontend implementation.", instructions)
        self.assertIn("not guaranteed to be local-only", output.getvalue())
        self.assertIn("Protect wetland habitats.", prompts[0])
        self.assertNotIn("Protect wetland habitats.", instructions)
        self.assertIn("../../../pages/river.md", source_references)
        self.assertIn(self.evidence_id, source_references)
        self.assertIn("references/sources.md", instructions)
        self.assertIn("not guaranteed to be local-only", instructions)
        self.assertIn("Content Skill saved", output.getvalue())

    def test_unapproved_proposal_is_refused_before_model_processing(self):
        data = json.loads((self.snapshot / "site-proposals.json").read_text(encoding="utf-8"))
        data["proposals"][0]["approval"] = {"status": "unapproved"}
        (self.snapshot / "site-proposals.json").write_text(json.dumps(data), encoding="utf-8")
        output = io.StringIO()
        errors = io.StringIO()
        model = lambda _prompt: self.fail("unapproved source content reached the model")

        with (
            patch("websplitter.cli.OpenCodeModel", return_value=model),
            redirect_stdout(output),
            redirect_stderr(errors),
        ):
            result = main(["skill", str(self.snapshot), "habitat"])

        self.assertEqual(result, 1)
        self.assertIn("unapproved", errors.getvalue())
        self.assertFalse((self.snapshot / ".opencode").exists())

    def test_each_approved_proposal_gets_its_own_skill(self):
        artifact = self.snapshot / "site-proposals.json"
        data = json.loads(artifact.read_text(encoding="utf-8"))
        second = dict(data["proposals"][0])
        second["id"] = "stream-access"
        second["name"] = "Stream access"
        second["purpose"] = {"text": "Help people find public stream access."}
        data["proposals"].append(second)
        artifact.write_text(json.dumps(data), encoding="utf-8")
        generated_prompts = []

        def model(prompt):
            generated_prompts.append(prompt)
            return SKILL_BODY

        with patch("websplitter.cli.OpenCodeModel", return_value=model):
            for proposal_id in ("habitat", "stream-access"):
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(main(["skill", str(self.snapshot), proposal_id]), 0)

        skills_root = self.snapshot / ".opencode" / "skills"
        self.assertEqual(
            {path.parent.name for path in skills_root.glob("*/SKILL.md")},
            {"habitat", "stream-access"},
        )
        self.assertIn('"name": "Stream access"', generated_prompts[1])

    def test_model_content_prescribing_frontend_work_is_not_saved(self):
        output = io.StringIO()
        errors = io.StringIO()
        unsafe_body = SKILL_BODY.replace(
            "- Author: draft only content supported by the sources.",
            "- Author: implement a React frontend with CSS for this content.",
        )

        with (
            patch("websplitter.cli.OpenCodeModel", return_value=lambda _prompt: unsafe_body),
            redirect_stdout(output),
            redirect_stderr(errors),
        ):
            result = main(["skill", str(self.snapshot), "habitat"])

        self.assertEqual(result, 1)
        self.assertIn("frontend implementation guidance", errors.getvalue())
        self.assertFalse((self.snapshot / ".opencode").exists())


if __name__ == "__main__":
    unittest.main()
