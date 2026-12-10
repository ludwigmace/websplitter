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

    def staged_model(self, legacy_result):
        """Adapt readable fixture artifacts to the three public generation prompts."""
        proposals = legacy_result.get("proposals", [])

        def citation_for(page):
            page_id = page["clean_page"]
            return {
                "clean_page": page_id,
                "page_summary_fields": ["summary"],
                "source_evidence": page.get("summary", {}).get("evidence", [])[:1],
            }

        def model(prompt):
            if prompt.startswith("Discover one coordinated set"):
                return json.dumps(
                    {
                        "subsites": [
                            {
                                key: proposal[key]
                                for key in (
                                    "id",
                                    "name",
                                    "organizing_lens",
                                    "purpose",
                                    "audience",
                                    "rationale",
                                    "tradeoffs",
                                )
                                if key in proposal
                            }
                            for proposal in proposals
                        ]
                    }
                )
            if prompt.startswith("Assign every submitted"):
                batch = json.loads(prompt.split("\n\nPage Summary batch:\n", 1)[1])
                assignments = []
                for page in batch:
                    membership_match = next(
                        (
                            (proposal, membership)
                            for proposal in proposals
                            for membership in proposal.get("pages", [])
                            if membership.get("clean_page") == page["clean_page"]
                        ),
                        None,
                    )
                    if membership_match:
                        proposal, membership = membership_match
                        citations = membership.get("citations", [])
                        reason = membership.get("reason", "Assigned using Page Summary evidence.")
                        subsite_id = proposal.get("id")
                    else:
                        citations = [citation_for(page)]
                        reason = "No source-supported Subsite assignment was generated."
                        subsite_id = None
                    assignments.append(
                        {
                            "clean_page": page["clean_page"],
                            "subsite_id": subsite_id,
                            "reason": {"text": reason, "citations": citations},
                            "overlap_explanation": None,
                            "citations": citations,
                        }
                    )
                return json.dumps({"assignments": assignments})
            concept = json.loads(
                prompt.split("\n\nProposed Subsite:\n", 1)[1].split(
                    "\n\nAssigned Page Summary batch:\n", 1
                )[0]
            )
            batch = json.loads(prompt.split("\n\nAssigned Page Summary batch:\n", 1)[1])
            original = next(
                proposal for proposal in proposals if proposal.get("id") == concept.get("id")
            )
            page_ids = {page["clean_page"] for page in batch}
            sections = []
            for section in original.get("navigation", []):
                destinations = [path for path in section.get("pages", []) if path in page_ids]
                if destinations:
                    sections.append({**section, "pages": destinations})
            return json.dumps({"navigation": sections})

        return model

    def test_generates_a_reviewable_proposal_with_page_and_source_provenance(self):
        response = {"proposals": [self.valid_proposal()], "unplaced_pages": []}
        prompts = []

        def model(prompt):
            prompts.append(prompt)
            return self.staged_model(response)(prompt)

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
        self.assertIn("Page Summary catalog", prompts[0])
        self.assertIn("Guidance on restoring wetland habitat.", prompts[0])
        self.assertIn("no more than 6 concepts", prompts[0])

    def test_discovery_prompt_uses_the_configured_subsite_ceiling(self):
        prompts = []

        def model(prompt):
            prompts.append(prompt)
            return json.dumps({"subsites": []})

        generate_site_proposals(
            self.snapshot,
            model,
            provider="configured test provider",
            max_subsites=4,
        )

        self.assertIn("no more than 4 concepts", prompts[0])

    def test_assignment_and_navigation_retries_stay_within_prompt_budget(self):
        source = self.valid_proposal()
        concept = {
            key: source[key]
            for key in (
                "id",
                "name",
                "organizing_lens",
                "purpose",
                "audience",
                "rationale",
                "tradeoffs",
            )
        }
        prompts = []
        assignment_attempts = 0
        navigation_attempts = 0

        def model(prompt):
            nonlocal assignment_attempts, navigation_attempts
            prompts.append(prompt)
            if prompt.startswith("Discover one coordinated set"):
                return json.dumps({"subsites": [concept]})
            if prompt.startswith("Assign every submitted"):
                assignment_attempts += 1
                if assignment_attempts < 3:
                    return json.dumps({"assignments": []})
                membership = source["pages"][0]
                return json.dumps(
                    {
                        "assignments": [
                            {
                                "clean_page": self.clean_page,
                                "subsite_id": "habitat",
                                "reason": {
                                    "text": membership["reason"],
                                    "citations": membership["citations"],
                                },
                                "overlap_explanation": None,
                                "citations": membership["citations"],
                            }
                        ]
                    }
                )
            navigation_attempts += 1
            if navigation_attempts == 1:
                return json.dumps({"navigation": []})
            return json.dumps({"navigation": source["navigation"]})

        result = generate_site_proposals(self.snapshot, model, provider="test")
        artifact = json.loads(result.read_text(encoding="utf-8"))

        self.assertEqual(assignment_attempts, 3)
        self.assertEqual(navigation_attempts, 2)
        self.assertTrue(all(len(prompt) <= 20_000 for prompt in prompts))
        self.assertEqual(artifact["proposals"][0]["navigation"][0]["pages"], [self.clean_page])

    def test_assignment_batch_is_left_unplaced_after_two_retries(self):
        source = self.valid_proposal()
        concept = {
            key: source[key]
            for key in (
                "id",
                "name",
                "organizing_lens",
                "purpose",
                "audience",
                "rationale",
                "tradeoffs",
            )
        }
        calls = []

        def model(prompt):
            calls.append(prompt)
            if prompt.startswith("Discover one coordinated set"):
                return json.dumps({"subsites": [concept]})
            return json.dumps({"assignments": []})

        result = generate_site_proposals(self.snapshot, model, provider="test")
        artifact = json.loads(result.read_text(encoding="utf-8"))

        self.assertEqual(len(calls), 4)
        self.assertEqual(artifact["proposals"], [])
        self.assertEqual(artifact["unplaced_pages"][0]["clean_page"], self.clean_page)
        self.assertIn("after two retries", artifact["unplaced_pages"][0]["reason"]["text"])

    def test_large_bounded_discovery_catalog_splits_assignment_prompts(self):
        extra_path = "pages/other.md"
        extra_url = "https://example.test/other"
        extra_evidence = f"page:{extra_url}#L1"
        (self.snapshot / extra_path).write_text("# Other\n", encoding="utf-8")
        (self.snapshot / "pages" / "other.metadata.json").write_text(
            json.dumps({"source_url": extra_url}), encoding="utf-8"
        )
        summaries_path = self.snapshot / "page-summaries.json"
        summaries = json.loads(summaries_path.read_text(encoding="utf-8"))
        summaries["pages"][0]["summary"]["text"] = "x" * 8_500
        extra = json.loads(
            json.dumps(summaries["pages"][0]).replace(self.evidence_id, extra_evidence)
        )
        extra["clean_page"] = extra_path
        extra["source_url"] = extra_url
        extra["summary"]["text"] = "y" * 8_500
        summaries["pages"].append(extra)
        summaries_path.write_text(json.dumps(summaries), encoding="utf-8")

        source = self.valid_proposal()
        concepts = []
        for index in range(6):
            concept = {
                key: source[key]
                for key in (
                    "id",
                    "name",
                    "organizing_lens",
                    "purpose",
                    "audience",
                    "rationale",
                    "tradeoffs",
                )
            }
            concept["id"] = f"subsite-{index}"
            concept["name"] = f"Subsite {index} " + "n" * 100
            concept["organizing_lens"]["description"] = "l" * 300
            for field in ("purpose", "audience", "rationale", "tradeoffs"):
                concept[field]["text"] = field + " " + "c" * 300
            concepts.append(concept)
        prompts = []
        assignment_batches = 0

        def model(prompt):
            nonlocal assignment_batches
            prompts.append(prompt)
            if prompt.startswith("Discover one coordinated set"):
                return json.dumps({"subsites": concepts})
            if prompt.startswith("Assign every submitted"):
                assignment_batches += 1
                pages = json.loads(prompt.split("\n\nPage Summary batch:\n", 1)[1])
                citation = source["pages"][0]["citations"]
                return json.dumps(
                    {
                        "assignments": [
                            {
                                "clean_page": page["clean_page"],
                                "subsite_id": "subsite-0",
                                "reason": {
                                    "text": "Grouped by the shared subject.",
                                    "citations": citation,
                                },
                                "overlap_explanation": None,
                                "citations": citation,
                            }
                            for page in pages
                        ]
                    }
                )
            pages = json.loads(prompt.split("\n\nAssigned Page Summary batch:\n", 1)[1])
            return json.dumps(
                {
                    "navigation": [
                        {
                            "label": "Overview",
                            "pages": [page["clean_page"] for page in pages],
                            "rationale": source["navigation"][0]["rationale"],
                        }
                    ]
                }
            )

        result = generate_site_proposals(self.snapshot, model, provider="test")
        artifact = json.loads(result.read_text(encoding="utf-8"))

        self.assertEqual(assignment_batches, 2)
        self.assertTrue(all(len(prompt) <= 20_000 for prompt in prompts))
        self.assertEqual(
            {page["clean_page"] for page in artifact["proposals"][0]["pages"]},
            {self.clean_page, extra_path},
        )

    def test_oversized_discovery_maps_and_reduces_with_traceable_bounded_prompts(self):
        summaries_path = self.snapshot / "page-summaries.json"
        summaries = json.loads(summaries_path.read_text(encoding="utf-8"))
        summaries["pages"] = []
        (self.snapshot / self.clean_page).unlink()
        (self.snapshot / "pages" / "river.metadata.json").unlink()
        expected_paths = set()
        for index in range(240):
            clean_page = f"pages/topic-{index}.md"
            source_url = f"https://example.test/topic-{index}"
            evidence_id = f"page:{source_url}#L1"
            expected_paths.add(clean_page)
            (self.snapshot / clean_page).write_text(f"# Topic {index}\n", encoding="utf-8")
            (self.snapshot / f"pages/topic-{index}.metadata.json").write_text(
                json.dumps({"source_url": source_url}), encoding="utf-8"
            )
            summaries["pages"].append(
                {
                    "clean_page": clean_page,
                    "source_url": source_url,
                    "summary": {
                        "text": f"Evidence about topic {index}. " + ("x" * 1_500),
                        "evidence": [evidence_id],
                    },
                    "observations": {},
                    "issues": [],
                }
            )
        summaries_path.write_text(json.dumps(summaries), encoding="utf-8")
        prompts = []

        def citations_for(pages):
            return [
                {
                    "clean_page": page["clean_page"],
                    "page_summary_fields": ["summary"],
                    "source_evidence": page["summary"]["evidence"],
                }
                for page in pages
            ]

        def model(prompt):
            prompts.append(prompt)
            self.assertLessEqual(len(prompt), 20_000)
            if prompt.startswith("Map these Page Summary pages"):
                pages = json.loads(prompt.split("\n\nPage Summary batch:\n", 1)[1])
                return json.dumps(
                    {
                        "clean_pages": [page["clean_page"] for page in pages],
                        "summary": "The pages cover evidence-backed topics. " + ("x" * 900),
                        "citations": citations_for(pages[:1]),
                    }
                )
            if prompt.startswith("Reduce these mapped Page Summary groups"):
                groups = json.loads(prompt.split("\n\nMapped Page Summary groups:\n", 1)[1])
                return json.dumps(
                    {
                        "clean_pages": [
                            clean_page for group in groups for clean_page in group["clean_pages"]
                        ],
                        "summary": "The pages cover evidence-backed topics.",
                        "citations": [
                            citation for group in groups for citation in group["citations"]
                        ][:8],
                    }
                )
            if prompt.startswith("Discover one coordinated set"):
                group_marker = "\n\nReduced Page Summary groups:\n"
                if group_marker in prompt:
                    groups = json.loads(prompt.split(group_marker, 1)[1])
                    citation = groups[0]["citations"][0]
                else:
                    self.fail("oversized discovery must use map/reduce")
                citation = {**citation, "page_summary_fields": ["summary"]}
                concept = self.valid_proposal()
                concept["organizing_lens"]["citations"] = [citation]
                for field in ("purpose", "audience", "rationale", "tradeoffs"):
                    concept[field]["citations"] = [citation]
                return json.dumps(
                    {
                        "subsites": [
                            {
                                key: concept[key]
                                for key in (
                                    "id",
                                    "name",
                                    "organizing_lens",
                                    "purpose",
                                    "audience",
                                    "rationale",
                                    "tradeoffs",
                                )
                            }
                        ]
                    }
                )
            if prompt.startswith("Assign every submitted"):
                batch = json.loads(prompt.split("\n\nPage Summary batch:\n", 1)[1])
                return json.dumps(
                    {
                        "assignments": [
                            {
                                "clean_page": page["clean_page"],
                                "subsite_id": "habitat",
                                "reason": {
                                    "text": "Grouped by its source-backed topic.",
                                    "citations": citations_for([page]),
                                },
                                "overlap_explanation": None,
                                "citations": citations_for([page]),
                            }
                            for page in batch
                        ]
                    }
                )
            batch = json.loads(prompt.split("\n\nAssigned Page Summary batch:\n", 1)[1])
            citation = citations_for(batch[:1])
            return json.dumps(
                {
                    "navigation": [
                        {
                            "label": "Topics",
                            "pages": [page["clean_page"] for page in batch],
                            "rationale": {
                                "text": "These pages provide topic guidance.",
                                "citations": citation,
                            },
                        }
                    ]
                }
            )

        result = generate_site_proposals(self.snapshot, model, provider="test")
        artifact = json.loads(result.read_text(encoding="utf-8"))

        self.assertTrue(
            any(prompt.startswith("Map these Page Summary pages") for prompt in prompts)
        )
        self.assertTrue(
            any(prompt.startswith("Reduce these mapped Page Summary groups") for prompt in prompts)
        )
        proposal = artifact["proposals"][0]
        self.assertEqual({page["clean_page"] for page in proposal["pages"]}, expected_paths)
        self.assertEqual(
            {path for section in proposal["navigation"] for path in section["pages"]},
            expected_paths,
        )
        self.assertEqual(artifact["unplaced_pages"], [])
        artifact_before_failure = result.read_bytes()

        def invalid_map(prompt):
            self.assertLessEqual(len(prompt), 20_000)
            return json.dumps({"clean_pages": [], "summary": "No paths retained.", "citations": []})

        with self.assertRaisesRegex(ValueError, "discovery map failed"):
            generate_site_proposals(self.snapshot, invalid_map, provider="test")
        self.assertEqual(result.read_bytes(), artifact_before_failure)

    def test_unrecoverable_navigation_failure_preserves_existing_artifact(self):
        extra_path = "pages/unclassified.md"
        (self.snapshot / extra_path).write_text("# Unclassified\n", encoding="utf-8")
        artifact = self.snapshot / "site-proposals.json"
        original_artifact = b'{"reviewed":"keep"}\n'
        artifact.write_bytes(original_artifact)
        source = self.valid_proposal()
        concept = {
            key: source[key]
            for key in (
                "id",
                "name",
                "organizing_lens",
                "purpose",
                "audience",
                "rationale",
                "tradeoffs",
            )
        }
        membership = source["pages"][0]

        def model(prompt):
            if prompt.startswith("Discover one coordinated set"):
                return json.dumps({"subsites": [concept]})
            if prompt.startswith("Assign every submitted"):
                batch = json.loads(prompt.split("\n\nPage Summary batch:\n", 1)[1])
                return json.dumps(
                    {
                        "assignments": [
                            {
                                "clean_page": page["clean_page"],
                                "subsite_id": "habitat",
                                "reason": {
                                    "text": "Grouped in the coordinated set.",
                                    "citations": membership["citations"],
                                },
                                "overlap_explanation": None,
                                "citations": membership["citations"],
                            }
                            for page in batch
                        ]
                    }
                )
            return json.dumps({"navigation": []})

        with self.assertRaisesRegex(ValueError, "no cited Page Summary evidence"):
            generate_site_proposals(self.snapshot, model, provider="test")

        self.assertEqual(artifact.read_bytes(), original_artifact)

    def test_oversized_discovery_prompt_fails_without_replacing_existing_artifact(self):
        artifact = self.snapshot / "site-proposals.json"
        original_artifact = b'{"previous":"reviewed"}\n'
        artifact.write_bytes(original_artifact)
        summaries_path = self.snapshot / "page-summaries.json"
        summaries = json.loads(summaries_path.read_text(encoding="utf-8"))
        summaries["pages"][0]["summary"]["text"] = "x" * 25_000
        summaries_path.write_text(json.dumps(summaries), encoding="utf-8")
        model_calls = []

        with self.assertRaisesRegex(ValueError, "single Clean Page cannot fit.*20,000"):
            generate_site_proposals(
                self.snapshot,
                lambda prompt: model_calls.append(prompt) or "{}",
                provider="configured test provider",
            )

        self.assertEqual(model_calls, [])
        self.assertEqual(artifact.read_bytes(), original_artifact)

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

    def test_unsupported_source_evidence_fails_discovery_without_replacing_artifact(self):
        response = self.valid_proposal()
        unsupported = self.citation(evidence=["page:https://example.test/river#L99"])
        for field in ("organizing_lens", "purpose", "audience", "rationale", "tradeoffs"):
            response[field]["citations"] = [unsupported]
        for membership in response["pages"]:
            membership["citations"] = [unsupported]
        for section in response["navigation"]:
            section["rationale"]["citations"] = [unsupported]

        artifact = self.snapshot / "site-proposals.json"
        original_artifact = b'{"reviewed":true}\n'
        artifact.write_bytes(original_artifact)
        with self.assertRaisesRegex(ValueError, "discovery failed"):
            generate_site_proposals(
                self.snapshot, self.staged_model({"proposals": [response]}), provider="OpenCode"
            )
        self.assertEqual(artifact.read_bytes(), original_artifact)

    def test_summary_citations_to_missing_source_lines_cannot_support_discovery(self):
        (self.snapshot / self.clean_page).write_text("# Changed source\n", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "discovery failed"):
            generate_site_proposals(
                self.snapshot,
                self.staged_model({"proposals": [self.valid_proposal()]}),
                provider="OpenCode",
            )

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

        with self.assertRaisesRegex(ValueError, "discovery failed"):
            generate_site_proposals(
                self.snapshot,
                self.staged_model({"proposals": [response]}),
                provider="OpenCode",
            )

    def test_generation_honors_the_configured_subsite_ceiling(self):
        proposals = []
        for index, kind in enumerate(("topic", "audience", "task", "journey")):
            proposal = self.valid_proposal()
            proposal["id"] = f"proposal-{index}"
            proposal["organizing_lens"]["kind"] = kind
            proposal["organizing_lens"]["description"] = f"Lens {kind}"
            proposals.append(proposal)

        result = generate_site_proposals(
            self.snapshot,
            self.staged_model({"proposals": proposals}),
            provider="OpenCode",
            max_subsites=3,
        )

        saved = json.loads(result.read_text(encoding="utf-8"))
        self.assertLessEqual(len(saved["proposals"]), 3)
        self.assertTrue(any("ceiling of 3" in issue for issue in saved["issues"]))

    def test_duplicate_subsite_ids_fail_discovery_without_writing_an_artifact(self):
        first = self.valid_proposal()
        first["pages"][0]["overlap_explanation"] = "This page supports both proposals."
        second = self.valid_proposal()
        second["organizing_lens"]["kind"] = "audience"
        second["organizing_lens"]["description"] = "Audience"
        second["pages"][0]["overlap_explanation"] = "This page supports both proposals."

        with self.assertRaisesRegex(ValueError, "discovery failed"):
            generate_site_proposals(
                self.snapshot,
                self.staged_model({"proposals": [first, second]}),
                provider="OpenCode",
            )

    def test_clean_page_without_a_page_summary_is_still_accounted_for(self):
        extra_path = self.snapshot / "pages" / "unclassified.md"
        extra_path.write_text("# Unclassified page\n", encoding="utf-8")

        result = generate_site_proposals(
            self.snapshot,
            self.staged_model({"proposals": []}),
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
            self.staged_model({"proposals": [response]}),
            provider="OpenCode",
        )

        saved = json.loads(result.read_text(encoding="utf-8"))
        self.assertEqual(len(saved["proposals"]), 1)
        self.assertEqual(
            {page for section in saved["proposals"][0]["navigation"] for page in section["pages"]},
            {self.clean_page, extra_path},
        )


if __name__ == "__main__":
    unittest.main()
