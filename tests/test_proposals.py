import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from websplitter.proposals import (
    approve_site_proposals,
    generate_site_proposals,
    require_approved_site_proposal,
)


class SiteProposalTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.snapshot = Path(self.temp_dir.name)
        pages = self.snapshot / "pages"
        pages.mkdir()
        self.clean_page = "pages/river.md"
        self.source_url = "https://example.test/river"
        (self.snapshot / self.clean_page).write_text(
            "# River restoration\n\nProtect wetland habitats.\n", encoding="utf-8"
        )
        (self.snapshot / "pages" / "river.metadata.json").write_text(
            json.dumps({"source_url": self.source_url}), encoding="utf-8"
        )
        (self.snapshot / "snapshot.json").write_text("{}", encoding="utf-8")
        self.evidence_id = f"page:{self.source_url}#L3"
        (self.snapshot / "page-summaries.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "pages": [
                        {
                            "clean_page": self.clean_page,
                            "source_url": self.source_url,
                            "summary": {
                                "text": "Guidance on restoring wetland habitat.",
                                "evidence": [self.evidence_id],
                            },
                            "observations": {
                                "topic": {
                                    "value": "Wetland restoration",
                                    "evidence": [self.evidence_id],
                                },
                                "audience": {"value": None, "evidence": []},
                                "page_type": {"value": "Guide", "evidence": [self.evidence_id]},
                                "tasks": [],
                                "named_entities": [],
                            },
                            "issues": [],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

    def citation(self, *, fields=("summary", "observations.topic"), evidence=None):
        return {
            "clean_page": self.clean_page,
            "page_summary_fields": list(fields),
            "source_evidence": [self.evidence_id] if evidence is None else evidence,
        }

    def valid_proposal(self):
        citation = self.citation()
        return {
            "id": "habitat",
            "name": "Habitat restoration",
            "organizing_lens": {
                "kind": "topic",
                "description": "Group material by ecological restoration topic.",
                "citations": [citation],
            },
            "purpose": {"text": "Help readers restore wetlands.", "citations": [citation]},
            "audience": {
                "text": "Readers interested in wetland restoration.",
                "citations": [citation],
            },
            "rationale": {
                "text": "The source page focuses on wetland restoration.",
                "citations": [citation],
            },
            "tradeoffs": {
                "text": "This focused site would omit unrelated company material.",
                "citations": [citation],
            },
            "pages": [
                {
                    "clean_page": self.clean_page,
                    "reason": "The page provides habitat restoration guidance.",
                    "overlap_explanation": None,
                    "citations": [citation],
                }
            ],
            "navigation": [
                {
                    "label": "Restoration guidance",
                    "pages": [self.clean_page],
                    "rationale": {
                        "text": "Start with the practical guidance.",
                        "citations": [citation],
                    },
                }
            ],
        }

    def test_generates_a_reviewable_proposal_with_page_and_source_provenance(self):
        response = {"proposals": [self.valid_proposal()], "unplaced_pages": []}
        prompts = []

        def model(prompt):
            prompts.append(prompt)
            return json.dumps(response)

        result = generate_site_proposals(self.snapshot, model, provider="configured test provider")

        saved = json.loads(result.read_text(encoding="utf-8"))
        self.assertEqual(result.name, "site-proposals.json")
        self.assertEqual(saved["schema_version"], 1)
        self.assertEqual(saved["processing"]["provider"], "configured test provider")
        proposal = saved["proposals"][0]
        self.assertEqual(proposal["approval"], {"status": "unapproved"})
        self.assertEqual(proposal["organizing_lens"]["kind"], "topic")
        self.assertEqual(proposal["purpose"]["text"], "Help readers restore wetlands.")
        self.assertEqual(proposal["audience"]["text"], "Readers interested in wetland restoration.")
        self.assertTrue(proposal["rationale"]["text"])
        self.assertTrue(proposal["tradeoffs"]["text"])
        self.assertEqual(proposal["pages"][0]["clean_page"], self.clean_page)
        self.assertEqual(proposal["navigation"][0]["pages"], [self.clean_page])
        self.assertEqual(
            proposal["pages"][0]["citations"][0]["source_evidence"], [self.evidence_id]
        )
        for field in ("organizing_lens", "purpose", "audience", "rationale", "tradeoffs"):
            self.assertTrue(proposal[field]["citations"])
        self.assertEqual(saved["unplaced_pages"], [])
        self.assertIn("Page Summaries", prompts[0])
        self.assertIn("Protect wetland habitats.", prompts[0])

    def test_only_approved_proposals_are_available_to_content_skill_generation(self):
        artifact = self.snapshot / "site-proposals.json"
        artifact.write_text(
            json.dumps(
                {
                    "proposals": [
                        {"id": "habitat", "name": "Habitat restoration"},
                        {"id": "streams", "name": "Stream access"},
                    ]
                }
            ),
            encoding="utf-8",
        )

        with self.assertRaisesRegex(ValueError, "unapproved.*before Content Skill generation"):
            require_approved_site_proposal(self.snapshot, "habitat")

        approve_site_proposals(self.snapshot, ["streams"])

        with self.assertRaisesRegex(ValueError, "unapproved.*before Content Skill generation"):
            require_approved_site_proposal(self.snapshot, "habitat")
        self.assertEqual(
            require_approved_site_proposal(self.snapshot, "streams")["name"],
            "Stream access",
        )

    def test_unsupported_source_evidence_rejects_proposal_and_accounts_for_its_page(self):
        response = self.valid_proposal()
        unsupported = self.citation(evidence=["page:https://example.test/river#L99"])
        for field in ("organizing_lens", "purpose", "audience", "rationale", "tradeoffs"):
            response[field]["citations"] = [unsupported]
        for membership in response["pages"]:
            membership["citations"] = [unsupported]
        for section in response["navigation"]:
            section["rationale"]["citations"] = [unsupported]

        result = generate_site_proposals(
            self.snapshot,
            lambda _prompt: json.dumps({"proposals": [response], "unplaced_pages": []}),
            provider="OpenCode",
        )

        saved = json.loads(result.read_text(encoding="utf-8"))
        self.assertEqual(saved["proposals"], [])
        self.assertEqual(saved["unplaced_pages"][0]["clean_page"], self.clean_page)
        self.assertIn(
            "No source-supported proposal assignment",
            saved["unplaced_pages"][0]["reason"]["text"],
        )
        self.assertTrue(any("rejected" in issue for issue in saved["issues"]))

    def test_summary_citations_to_missing_source_lines_cannot_support_a_proposal(self):
        (self.snapshot / self.clean_page).write_text("# Changed source\n", encoding="utf-8")

        result = generate_site_proposals(
            self.snapshot,
            lambda _prompt: json.dumps(
                {"proposals": [self.valid_proposal()], "unplaced_pages": []}
            ),
            provider="OpenCode",
        )

        saved = json.loads(result.read_text(encoding="utf-8"))
        self.assertEqual(saved["proposals"], [])
        self.assertEqual(saved["unplaced_pages"][0]["clean_page"], self.clean_page)

    def test_unknown_page_summary_observations_cannot_be_cited_as_supported_claims(self):
        summaries_path = self.snapshot / "page-summaries.json"
        summaries = json.loads(summaries_path.read_text(encoding="utf-8"))
        summaries["pages"][0]["observations"]["audience"]["evidence"] = [self.evidence_id]
        summaries_path.write_text(json.dumps(summaries), encoding="utf-8")
        response = self.valid_proposal()
        unsupported = self.citation(fields=("observations.audience",))
        for field in ("organizing_lens", "purpose", "audience", "rationale", "tradeoffs"):
            response[field]["citations"] = [unsupported]
        for membership in response["pages"]:
            membership["citations"] = [unsupported]
        for section in response["navigation"]:
            section["rationale"]["citations"] = [unsupported]

        result = generate_site_proposals(
            self.snapshot,
            lambda _prompt: json.dumps({"proposals": [response], "unplaced_pages": []}),
            provider="OpenCode",
        )

        saved = json.loads(result.read_text(encoding="utf-8"))
        self.assertEqual(saved["proposals"], [])
        self.assertTrue(any("rejected" in issue for issue in saved["issues"]))

    def test_generation_never_returns_more_than_three_proposals(self):
        proposals = []
        for index, kind in enumerate(("topic", "audience", "task", "journey")):
            proposal = self.valid_proposal()
            proposal["id"] = f"proposal-{index}"
            proposal["organizing_lens"]["kind"] = kind
            proposal["organizing_lens"]["description"] = f"Lens {kind}"
            proposal["pages"][0]["overlap_explanation"] = (
                "The page supports both this audience lens and the other candidate lenses."
            )
            proposals.append(proposal)

        result = generate_site_proposals(
            self.snapshot,
            lambda _prompt: json.dumps({"proposals": proposals, "unplaced_pages": []}),
            provider="OpenCode",
        )

        saved = json.loads(result.read_text(encoding="utf-8"))
        self.assertEqual(len(saved["proposals"]), 3)
        self.assertTrue(
            all(proposal["pages"][0]["overlap_explanation"] for proposal in saved["proposals"])
        )
        self.assertTrue(any("maximum of three" in issue for issue in saved["issues"]))

    def test_proposal_ids_are_unique_in_the_saved_artifact(self):
        first = self.valid_proposal()
        first["pages"][0]["overlap_explanation"] = "This page supports both proposals."
        second = self.valid_proposal()
        second["organizing_lens"]["kind"] = "audience"
        second["organizing_lens"]["description"] = "Audience"
        second["pages"][0]["overlap_explanation"] = "This page supports both proposals."

        result = generate_site_proposals(
            self.snapshot,
            lambda _prompt: json.dumps({"proposals": [first, second], "unplaced_pages": []}),
            provider="OpenCode",
        )

        saved = json.loads(result.read_text(encoding="utf-8"))
        self.assertEqual([proposal["id"] for proposal in saved["proposals"]], ["habitat"])
        self.assertTrue(any("duplicate proposal id" in issue for issue in saved["issues"]))

    def test_unexplained_overlap_is_removed_and_page_is_marked_unplaced(self):
        first = self.valid_proposal()
        second = self.valid_proposal()
        second["id"] = "second"
        second["organizing_lens"]["kind"] = "audience"
        second["organizing_lens"]["description"] = "Audience"

        result = generate_site_proposals(
            self.snapshot,
            lambda _prompt: json.dumps({"proposals": [first, second], "unplaced_pages": []}),
            provider="OpenCode",
        )

        saved = json.loads(result.read_text(encoding="utf-8"))
        self.assertEqual(saved["proposals"], [])
        self.assertEqual(
            [page["clean_page"] for page in saved["unplaced_pages"]], [self.clean_page]
        )
        self.assertTrue(any("unexplained overlap" in issue for issue in saved["issues"]))

    def test_clean_page_without_a_page_summary_is_still_accounted_for(self):
        extra_path = self.snapshot / "pages" / "unclassified.md"
        extra_path.write_text("# Unclassified page\n", encoding="utf-8")

        result = generate_site_proposals(
            self.snapshot,
            lambda _prompt: json.dumps({"proposals": [], "unplaced_pages": []}),
            provider="OpenCode",
        )

        saved = json.loads(result.read_text(encoding="utf-8"))
        self.assertEqual(
            {page["clean_page"] for page in saved["unplaced_pages"]},
            {self.clean_page, "pages/unclassified.md"},
        )

    def test_navigation_outline_covers_every_proposal_member(self):
        extra_path = "pages/stream.md"
        extra_url = "https://example.test/stream"
        (self.snapshot / extra_path).write_text(
            "# Stream access\n\nFind public stream access points.\n", encoding="utf-8"
        )
        (self.snapshot / "pages" / "stream.metadata.json").write_text(
            json.dumps({"source_url": extra_url}), encoding="utf-8"
        )
        summaries_path = self.snapshot / "page-summaries.json"
        summaries = json.loads(summaries_path.read_text(encoding="utf-8"))
        summaries["pages"].append(
            {
                "clean_page": extra_path,
                "source_url": extra_url,
                "summary": {
                    "text": "Information about public stream access points.",
                    "evidence": [f"page:{extra_url}#L3"],
                },
                "observations": {
                    "topic": {
                        "value": "Stream access",
                        "evidence": [f"page:{extra_url}#L3"],
                    },
                    "audience": {"value": None, "evidence": []},
                    "page_type": {"value": "Directory", "evidence": [f"page:{extra_url}#L1"]},
                    "tasks": [],
                    "named_entities": [],
                },
                "issues": [],
            }
        )
        summaries_path.write_text(json.dumps(summaries), encoding="utf-8")
        response = self.valid_proposal()
        extra_citation = {
            "clean_page": extra_path,
            "page_summary_fields": ["summary", "observations.topic"],
            "source_evidence": [f"page:{extra_url}#L3"],
        }
        second_membership = deepcopy(response["pages"][0])
        second_membership["clean_page"] = extra_path
        second_membership["citations"] = [extra_citation]
        response["pages"].append(second_membership)

        result = generate_site_proposals(
            self.snapshot,
            lambda _prompt: json.dumps({"proposals": [response], "unplaced_pages": []}),
            provider="OpenCode",
        )

        saved = json.loads(result.read_text(encoding="utf-8"))
        self.assertEqual(saved["proposals"], [])
        self.assertEqual(
            {page["clean_page"] for page in saved["unplaced_pages"]},
            {self.clean_page, extra_path},
        )


if __name__ == "__main__":
    unittest.main()
