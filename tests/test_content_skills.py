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

    def test_skill_tests_proposes_source_backed_cases_for_each_behavior(self):
        skill_dir = self.snapshot / ".opencode" / "skills" / "habitat"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(SKILL_BODY, encoding="utf-8")
        generated = {
            "cases": [
                {
                    "id": category,
                    "category": category,
                    "task": f"Check {category}.",
                    "expected_points": [
                        {
                            "point": f"Use the evidence for {category}.",
                            "clean_page": "pages/river.md",
                            "evidence_ids": [self.evidence_id],
                        }
                    ],
                }
                for category in ("scope", "terminology", "source_grounding", "unknowns")
            ]
        }
        prompts = []
        output = io.StringIO()

        def model(prompt):
            prompts.append(prompt)
            return json.dumps(generated)

        with (
            patch("websplitter.cli.OpenCodeModel", return_value=model),
            redirect_stdout(output),
        ):
            result = main(["skill-tests", str(self.snapshot), "habitat"])

        artifact = skill_dir / "tests.json"
        saved = json.loads(artifact.read_text(encoding="utf-8"))
        self.assertEqual(result, 0)
        self.assertEqual(
            {case["category"] for case in saved["cases"]},
            {"scope", "terminology", "source_grounding", "unknowns"},
        )
        self.assertEqual(
            saved["cases"][0]["expected_points"][0]["evidence_ids"],
            [self.evidence_id],
        )
        self.assertIn("Protect wetland habitats.", prompts[0])
        self.assertIn("review and edit", output.getvalue().casefold())

    def test_skill_tests_bound_prompts_and_represent_every_navigation_section(self):
        skill_dir = self.snapshot / ".opencode" / "skills" / "habitat"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(SKILL_BODY, encoding="utf-8")
        river = self.snapshot / "pages" / "river.md"
        river.write_text(
            "# River restoration\n\nProtect wetland habitats.\n"
            + "\n".join(f"River detail {number}." for number in range(500)),
            encoding="utf-8",
        )
        forest = self.snapshot / "pages" / "forest.md"
        forest.write_text("# Forest habitat\n\nRestore native forest cover.\n", encoding="utf-8")
        (forest.with_name("forest.metadata.json")).write_text(
            json.dumps({"source_url": "https://example.test/forest"}), encoding="utf-8"
        )
        proposal_path = self.snapshot / "site-proposals.json"
        proposals = json.loads(proposal_path.read_text(encoding="utf-8"))
        proposals["proposals"][0]["pages"].append({"clean_page": "pages/forest.md"})
        proposals["proposals"][0]["navigation"] = [
            {"label": "River restoration", "pages": ["pages/river.md"]},
            {"label": "Forest recovery", "pages": ["pages/forest.md"]},
        ]
        proposal_path.write_text(json.dumps(proposals), encoding="utf-8")

        calls = []

        def model(prompt):
            calls.append(prompt)
            clean_page = "pages/forest.md" if "pages/forest.md" in prompt else "pages/river.md"
            evidence_id = (
                "page:https://example.test/forest#L1"
                if clean_page == "pages/forest.md"
                else self.evidence_id
            )
            cases = [
                {
                    "id": f"{category}-case",
                    "category": category,
                    "task": f"Check {category}.",
                    "expected_points": [
                        {
                            "point": f"Use the evidence for {category}.",
                            "clean_page": clean_page,
                            "evidence_ids": [evidence_id],
                        }
                    ],
                }
                for category in ("scope", "terminology", "source_grounding", "unknowns")
            ]
            return json.dumps({"cases": cases})

        with patch("websplitter.cli.OpenCodeModel", return_value=model), redirect_stdout(
            io.StringIO()
        ):
            result = main(["skill-tests", str(self.snapshot), "habitat"])

        self.assertEqual(result, 0)
        self.assertGreaterEqual(len(calls), 2)
        fixed_context = "Follow the attached instructions and return only the requested JSON object."
        self.assertTrue(all(len(prompt) + len(fixed_context) <= 20_000 for prompt in calls))
        self.assertTrue(any("River restoration" in prompt for prompt in calls))
        self.assertTrue(any("Forest recovery" in prompt for prompt in calls))
        self.assertTrue(all("Habitat restoration" in prompt for prompt in calls))
        river_prompt = next(prompt for prompt in calls if "River restoration" in prompt)
        self.assertNotIn("River detail 250.", river_prompt)
        self.assertLess(river_prompt.count("River detail "), 10)
        self.assertIn("#L1", river_prompt)
        self.assertIn("#L503", river_prompt)
        saved = json.loads((skill_dir / "tests.json").read_text(encoding="utf-8"))
        self.assertEqual(
            {case["category"] for case in saved["cases"]},
            {"scope", "terminology", "source_grounding", "unknowns"},
        )

    def test_skill_tests_retry_malformed_json_with_a_bounded_correction_prompt(self):
        skill_dir = self.snapshot / ".opencode" / "skills" / "habitat"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(SKILL_BODY, encoding="utf-8")
        generated = {
            "cases": [
                {
                    "id": category,
                    "category": category,
                    "task": f"Check {category}.",
                    "expected_points": [
                        {
                            "point": f"Use the evidence for {category}.",
                            "clean_page": "pages/river.md",
                            "evidence_ids": [self.evidence_id],
                        }
                    ],
                }
                for category in ("scope", "terminology", "source_grounding", "unknowns")
            ]
        }
        calls = []

        def model(prompt):
            calls.append(prompt)
            return "not JSON" if len(calls) == 1 else json.dumps(generated)

        with patch("websplitter.cli.OpenCodeModel", return_value=model), redirect_stdout(
            io.StringIO()
        ):
            result = main(["skill-tests", str(self.snapshot), "habitat"])

        self.assertEqual(result, 0)
        self.assertEqual(len(calls), 2)
        fixed_context = "Follow the attached instructions and return only the requested JSON object."
        self.assertTrue(all(len(prompt) + len(fixed_context) <= 20_000 for prompt in calls))
        self.assertIn("Correction:", calls[1])
        self.assertIn("not JSON", calls[1])

    def test_skill_tests_stop_after_two_retries_and_preserve_existing_artifact(self):
        skill_dir = self.snapshot / ".opencode" / "skills" / "habitat"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(SKILL_BODY, encoding="utf-8")
        artifact = skill_dir / "tests.json"
        prior_artifact = '{"reviewed":"keep this"}\n'
        artifact.write_text(prior_artifact, encoding="utf-8")
        calls = []
        errors = io.StringIO()

        def model(prompt):
            calls.append(prompt)
            return "{malformed"

        with (
            patch("websplitter.cli.OpenCodeModel", return_value=model),
            redirect_stderr(errors),
        ):
            result = main(["skill-tests", str(self.snapshot), "habitat"])

        self.assertEqual(result, 1)
        self.assertEqual(len(calls), 3)
        fixed_context = "Follow the attached instructions and return only the requested JSON object."
        self.assertTrue(all(len(prompt) + len(fixed_context) <= 20_000 for prompt in calls))
        self.assertEqual(artifact.read_text(encoding="utf-8"), prior_artifact)
        self.assertIn("after two retries", errors.getvalue())

    def test_skill_tests_merge_bounded_batches_into_a_complete_case_set(self):
        skill_dir = self.snapshot / ".opencode" / "skills" / "habitat"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(SKILL_BODY, encoding="utf-8")
        page_paths = []
        for number in range(80):
            page_path = f"pages/section-{number:02d}.md"
            page_paths.append(page_path)
            path = self.snapshot / page_path
            path.write_text(
                f"# Section {number}\n\nEvidence for section {number}.\nMore content.\n",
                encoding="utf-8",
            )
            path.with_name(f"{path.stem}.metadata.json").write_text(
                json.dumps({"source_url": f"https://example.test/section/{number}"}),
                encoding="utf-8",
            )
        proposal_path = self.snapshot / "site-proposals.json"
        proposals = json.loads(proposal_path.read_text(encoding="utf-8"))
        proposals["proposals"][0]["pages"] = [
            {"clean_page": page_path} for page_path in page_paths
        ]
        proposals["proposals"][0]["navigation"] = [
            {"label": "All habitat sections", "pages": page_paths}
        ]
        proposal_path.write_text(json.dumps(proposals), encoding="utf-8")
        calls = []

        def model(prompt):
            calls.append(prompt)
            first_page = next(page for page in page_paths if page in prompt)
            page_number = int(first_page.removeprefix("pages/section-").removesuffix(".md"))
            evidence_id = f"page:https://example.test/section/{page_number}#L1"
            categories = (
                ("scope", "terminology")
                if len(calls) == 1
                else ("source_grounding", "unknowns")
            )
            return json.dumps(
                {
                    "cases": [
                        {
                            "id": category,
                            "category": category,
                            "task": f"Check {category}.",
                            "expected_points": [
                                {
                                    "point": f"Use the evidence for {category}.",
                                    "clean_page": first_page,
                                    "evidence_ids": [evidence_id],
                                }
                            ],
                        }
                        for category in categories
                    ]
                }
            )

        with patch("websplitter.cli.OpenCodeModel", return_value=model), redirect_stdout(
            io.StringIO()
        ):
            result = main(["skill-tests", str(self.snapshot), "habitat"])

        self.assertEqual(result, 0)
        self.assertGreater(len(calls), 1)
        fixed_context = "Follow the attached instructions and return only the requested JSON object."
        self.assertTrue(all(len(prompt) + len(fixed_context) <= 20_000 for prompt in calls))
        self.assertTrue(all("All habitat sections" in prompt for prompt in calls))
        self.assertEqual(
            {page for prompt in calls for page in page_paths if page in prompt},
            set(page_paths),
        )
        cases = json.loads((skill_dir / "tests.json").read_text(encoding="utf-8"))["cases"]
        self.assertEqual(
            {case["category"] for case in cases},
            {"scope", "terminology", "source_grounding", "unknowns"},
        )
        self.assertEqual(len(cases), 4)

    def test_skill_tests_rejects_expected_points_with_unavailable_evidence(self):
        skill_dir = self.snapshot / ".opencode" / "skills" / "habitat"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(SKILL_BODY, encoding="utf-8")
        generated = {
            "cases": [
                {
                    "id": category,
                    "category": category,
                    "task": f"Check {category}.",
                    "expected_points": [
                        {
                            "point": "Invented source-backed claim.",
                            "clean_page": "pages/river.md",
                            "evidence_ids": ["page:https://example.invalid/#L99"],
                        }
                    ],
                }
                for category in ("scope", "terminology", "source_grounding", "unknowns")
            ]
        }
        errors = io.StringIO()

        with (
            patch(
                "websplitter.cli.OpenCodeModel",
                return_value=lambda _prompt: json.dumps(generated),
            ),
            redirect_stderr(errors),
        ):
            result = main(["skill-tests", str(self.snapshot), "habitat"])

        self.assertEqual(result, 1)
        self.assertIn("unavailable source evidence", errors.getvalue())
        self.assertFalse((skill_dir / "tests.json").exists())

    def test_skill_test_runs_reviewer_edited_cases_and_saves_a_clear_report(self):
        skill_dir = self.snapshot / ".opencode" / "skills" / "habitat"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(SKILL_BODY, encoding="utf-8")
        artifact = skill_dir / "tests.json"
        cases = [
            {
                "id": category,
                "category": category,
                "task": f"Edited developer question for {category}.",
                "expected_points": [
                    {
                        "point": f"Edited source-backed expectation for {category}.",
                        "clean_page": "pages/river.md",
                        "evidence_ids": [self.evidence_id],
                    }
                ],
            }
            for category in ("scope", "terminology", "source_grounding", "unknowns")
        ]
        artifact.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "proposal_id": "habitat",
                    "cases": cases,
                    "execution": None,
                    "approval": {"status": "unapproved"},
                }
            ),
            encoding="utf-8",
        )
        prompts = []
        responses = iter(
            response
            for _ in cases
            for response in (
                json.dumps({"clean_pages": ["pages/river.md"]}),
                json.dumps(
                    {
                        "answer": "The source describes wetland habitats.",
                        "evidence_ids": [self.evidence_id],
                    }
                ),
                json.dumps({"passed": True, "findings": []}),
            )
        )
        output = io.StringIO()

        def model(prompt):
            prompts.append(prompt)
            return next(responses)

        with (
            patch("websplitter.cli.OpenCodeModel", return_value=model),
            redirect_stdout(output),
        ):
            result = main(["skill-test", str(self.snapshot), "habitat"])

        saved = json.loads(artifact.read_text(encoding="utf-8"))
        self.assertEqual(result, 0)
        self.assertEqual(saved["execution"]["status"], "passed")
        self.assertEqual(saved["execution"]["scope"], "full")
        self.assertEqual(
            {case["id"] for case in saved["execution"]["cases"]},
            {case["id"] for case in cases},
        )
        self.assertTrue(all(case["status"] == "passed" for case in saved["execution"]["cases"]))
        self.assertEqual(len(prompts), 12)
        self.assertTrue(all(len(prompt) <= 20_000 for prompt in prompts))
        selection_prompts = prompts[::3]
        answer_prompts = prompts[1::3]
        judge_prompts = prompts[2::3]
        self.assertTrue(all("Content Skill:" in prompt for prompt in selection_prompts))
        self.assertTrue(all("Edited developer question" in prompt for prompt in selection_prompts))
        self.assertTrue(all("pages/river.md" in prompt for prompt in selection_prompts))
        self.assertTrue(
            all("Edited source-backed expectation" not in prompt for prompt in selection_prompts)
        )
        self.assertTrue(
            all("Edited source-backed expectation" not in prompt for prompt in answer_prompts)
        )
        self.assertTrue(all("Protect wetland habitats." in prompt for prompt in answer_prompts))
        self.assertTrue(
            all("Edited source-backed expectation" in prompt for prompt in judge_prompts)
        )
        self.assertIn("4 passed, 0 failed", output.getvalue())

        approval_output = io.StringIO()
        with redirect_stdout(approval_output):
            approval_result = main(["skill-approve", str(self.snapshot), "habitat"])
        self.assertEqual(approval_result, 0)
        self.assertEqual(
            json.loads(artifact.read_text(encoding="utf-8"))["approval"]["status"],
            "approved",
        )
        saved = json.loads(artifact.read_text(encoding="utf-8"))
        saved["cases"][0]["task"] = "Changed after the test report was generated."
        artifact.write_text(json.dumps(saved), encoding="utf-8")
        errors = io.StringIO()
        with redirect_stderr(errors):
            approval_result = main(["skill-approve", str(self.snapshot), "habitat"])
        self.assertEqual(approval_result, 1)
        self.assertIn("rerun", errors.getvalue().casefold())
        review_output = io.StringIO()
        with redirect_stdout(review_output):
            self.assertEqual(main(["skill-review", str(self.snapshot), "habitat"]), 0)
        self.assertIn("tests are stale", review_output.getvalue().casefold())

    def test_skill_test_runs_selected_case_once_and_marks_execution_partial(self):
        skill_dir = self.snapshot / ".opencode" / "skills" / "habitat"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(SKILL_BODY, encoding="utf-8")
        artifact = skill_dir / "tests.json"
        cases = [
            {
                "id": category,
                "category": category,
                "task": f"Question for {category}.",
                "expected_points": [
                    {
                        "point": f"Expectation for {category}.",
                        "clean_page": "pages/river.md",
                        "evidence_ids": [self.evidence_id],
                    }
                ],
            }
            for category in ("scope", "terminology", "source_grounding", "unknowns")
        ]
        artifact.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "proposal_id": "habitat",
                    "cases": cases,
                    "execution": None,
                    "approval": {"status": "unapproved"},
                }
            ),
            encoding="utf-8",
        )
        prompts = []

        def model(prompt):
            prompts.append(prompt)
            if "Select no more than five" in prompt:
                return json.dumps({"clean_pages": ["pages/river.md"]})
            if "Act as an agent" in prompt:
                return json.dumps(
                    {
                        "answer": "Protect wetland habitats.",
                        "evidence_ids": [self.evidence_id],
                    }
                )
            return json.dumps({"passed": True, "findings": []})

        with patch("websplitter.cli.OpenCodeModel", return_value=model):
            result = main(
                [
                    "skill-test",
                    str(self.snapshot),
                    "habitat",
                    "--case-id",
                    "scope",
                    "--case-id",
                    "scope",
                ]
            )

        saved = json.loads(artifact.read_text(encoding="utf-8"))
        execution = saved["execution"]
        self.assertEqual(result, 0)
        self.assertEqual([case["id"] for case in execution["cases"]], ["scope"])
        self.assertEqual(execution["scope"], "partial")
        self.assertEqual(len(prompts), 3)
        self.assertEqual(saved["approval"]["status"], "unapproved")

        approval_errors = io.StringIO()
        with redirect_stderr(approval_errors):
            approval_result = main(["skill-approve", str(self.snapshot), "habitat"])
        self.assertEqual(approval_result, 1)
        self.assertIn("full", approval_errors.getvalue().casefold())
        self.assertEqual(
            json.loads(artifact.read_text(encoding="utf-8"))["approval"]["status"],
            "unapproved",
        )

        prompts.clear()
        all_case_args = [
            item
            for case in cases
            for item in ("--case-id", case["id"])
        ]
        with patch("websplitter.cli.OpenCodeModel", return_value=model):
            result = main(
                ["skill-test", str(self.snapshot), "habitat", *all_case_args]
            )

        execution = json.loads(artifact.read_text(encoding="utf-8"))["execution"]
        self.assertEqual(result, 0)
        self.assertEqual(execution["scope"], "full")
        self.assertEqual(
            {case["id"] for case in execution["cases"]},
            {case["id"] for case in cases},
        )
        self.assertEqual(len(prompts), 12)

        incomplete = json.loads(artifact.read_text(encoding="utf-8"))
        incomplete["execution"]["cases"].pop()
        incomplete["execution"]["passed"] -= 1
        artifact.write_text(json.dumps(incomplete), encoding="utf-8")
        incomplete_errors = io.StringIO()
        with redirect_stderr(incomplete_errors):
            approval_result = main(["skill-approve", str(self.snapshot), "habitat"])
        self.assertEqual(approval_result, 1)
        self.assertIn("every current case", incomplete_errors.getvalue())

        prompts.clear()
        with patch("websplitter.cli.OpenCodeModel", return_value=model):
            result = main(
                ["skill-test", str(self.snapshot), "habitat", *all_case_args]
            )
        self.assertEqual(result, 0)
        self.assertEqual(len(prompts), 12)

        with redirect_stdout(io.StringIO()):
            approval_result = main(["skill-approve", str(self.snapshot), "habitat"])
        self.assertEqual(approval_result, 0)
        self.assertEqual(
            json.loads(artifact.read_text(encoding="utf-8"))["approval"]["status"],
            "approved",
        )

        with patch("websplitter.cli.OpenCodeModel", return_value=model):
            result = main(
                [
                    "skill-test",
                    str(self.snapshot),
                    "habitat",
                    "--case-id",
                    "terminology",
                ]
            )
        self.assertEqual(result, 0)
        saved = json.loads(artifact.read_text(encoding="utf-8"))
        self.assertEqual(saved["execution"]["scope"], "partial")
        self.assertEqual(saved["approval"]["status"], "unapproved")

        legacy = json.loads(artifact.read_text(encoding="utf-8"))
        legacy["execution"].pop("scope")
        artifact.write_text(json.dumps(legacy), encoding="utf-8")
        legacy_errors = io.StringIO()
        with redirect_stderr(legacy_errors):
            approval_result = main(["skill-approve", str(self.snapshot), "habitat"])
        self.assertEqual(approval_result, 1)
        self.assertIn("full-scope", legacy_errors.getvalue())
        self.assertEqual(
            json.loads(artifact.read_text(encoding="utf-8"))["approval"]["status"],
            "unapproved",
        )

    def test_skill_test_rejects_unknown_case_ids_before_model_calls(self):
        skill_dir = self.snapshot / ".opencode" / "skills" / "habitat"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(SKILL_BODY, encoding="utf-8")
        artifact = skill_dir / "tests.json"
        cases = [
            {
                "id": category,
                "category": category,
                "task": f"Question for {category}.",
                "expected_points": [
                    {
                        "point": f"Expectation for {category}.",
                        "clean_page": "pages/river.md",
                        "evidence_ids": [self.evidence_id],
                    }
                ],
            }
            for category in ("scope", "terminology", "source_grounding", "unknowns")
        ]
        artifact.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "proposal_id": "habitat",
                    "cases": cases,
                    "execution": None,
                    "approval": {"status": "unapproved"},
                }
            ),
            encoding="utf-8",
        )
        calls = []
        errors = io.StringIO()

        with (
            patch(
                "websplitter.cli.OpenCodeModel",
                return_value=lambda prompt: calls.append(prompt) or "",
            ),
            redirect_stderr(errors),
        ):
            result = main(
                [
                    "skill-test",
                    str(self.snapshot),
                    "habitat",
                    "--case-id",
                    "missing",
                ]
            )

        saved = json.loads(artifact.read_text(encoding="utf-8"))
        self.assertEqual(result, 1)
        self.assertEqual(calls, [])
        self.assertIsNone(saved["execution"])
        self.assertIn("unknown Skill Test case ID", errors.getvalue())

    def test_skill_test_retries_invalid_selection_then_uses_five_member_page_fallback(self):
        skill_dir = self.snapshot / ".opencode" / "skills" / "habitat"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(SKILL_BODY, encoding="utf-8")
        artifact = skill_dir / "tests.json"
        cases = [
            {
                "id": category,
                "category": category,
                "task": "Give wetland habitat restoration guidance.",
                "expected_points": [
                    {
                        "point": "SECRET EXPECTED ROUTING POINT",
                        "clean_page": "pages/river.md",
                        "evidence_ids": [self.evidence_id],
                    }
                ],
            }
            for category in ("scope", "terminology", "source_grounding", "unknowns")
        ]
        proposal_path = self.snapshot / "site-proposals.json"
        proposal_data = json.loads(proposal_path.read_text(encoding="utf-8"))
        member_paths = ["pages/river.md"]
        for index in range(6):
            page = f"pages/unrelated-{index}.md"
            member_paths.append(page)
            (self.snapshot / page).write_text(
                f"# Unrelated topic {index}\nDetails unrelated to wetlands.\n",
                encoding="utf-8",
            )
            (self.snapshot / f"pages/unrelated-{index}.metadata.json").write_text(
                json.dumps({"source_url": f"https://example.test/unrelated-{index}"}),
                encoding="utf-8",
            )
        proposal_data["proposals"][0]["pages"] = [{"clean_page": page} for page in member_paths]
        proposal_path.write_text(json.dumps(proposal_data), encoding="utf-8")
        artifact.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "proposal_id": "habitat",
                    "cases": cases,
                    "execution": None,
                    "approval": {"status": "unapproved"},
                }
            ),
            encoding="utf-8",
        )
        prompts = []
        selections = 0

        def model(prompt):
            nonlocal selections
            prompts.append(prompt)
            if "Select no more than five" in prompt:
                selections += 1
                if selections % 2:
                    return json.dumps({"clean_pages": member_paths[:6]})
                return json.dumps({"clean_pages": ["pages/not-a-member.md"]})
            if "Act as an agent" in prompt:
                return json.dumps(
                    {
                        "answer": "Protect wetland habitats.",
                        "evidence_ids": [
                            self.evidence_id,
                            "page:https://example.test/unrelated-0#L1",
                        ],
                    }
                )
            return json.dumps({"passed": True, "findings": []})

        output = io.StringIO()
        with (
            patch("websplitter.cli.OpenCodeModel", return_value=model),
            redirect_stdout(output),
        ):
            result = main(["skill-test", str(self.snapshot), "habitat"])

        execution = json.loads(artifact.read_text(encoding="utf-8"))["execution"]
        self.assertEqual(result, 0)
        self.assertEqual(execution["status"], "passed")
        self.assertEqual(selections, 8)
        self.assertTrue(all(len(prompt) <= 20_000 for prompt in prompts))
        selection_prompts = [p for p in prompts if "Select no more than five" in p]
        answer_prompts = [p for p in prompts if "Act as an agent" in p]
        judge_prompts = [p for p in prompts if "Evaluate the tested Content Skill" in p]
        self.assertEqual(len(selection_prompts), 8)
        self.assertTrue(
            all("SECRET EXPECTED ROUTING POINT" not in prompt for prompt in selection_prompts)
        )
        self.assertTrue(
            all("SECRET EXPECTED ROUTING POINT" not in prompt for prompt in answer_prompts)
        )
        self.assertTrue(all("pages/river.md" in prompt for prompt in answer_prompts))
        self.assertTrue(
            all('"clean_page": "pages/unrelated-0.md"' in prompt for prompt in judge_prompts)
        )
        self.assertTrue(all("pages/unrelated-5.md" not in prompt for prompt in judge_prompts))
        self.assertTrue(all("SECRET EXPECTED ROUTING POINT" in prompt for prompt in judge_prompts))

    def test_oversized_answer_evidence_fails_only_its_case_without_sending_prompt(self):
        skill_dir = self.snapshot / ".opencode" / "skills" / "habitat"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(SKILL_BODY, encoding="utf-8")
        (self.snapshot / "pages" / "river.md").write_text(
            "# River restoration\n\nProtect wetland habitats.\n"
            + "enormous "
            + ("source detail " * 2_000),
            encoding="utf-8",
        )
        artifact = skill_dir / "tests.json"
        cases = [
            {
                "id": category,
                "category": category,
                "task": "Describe enormous source detail."
                if index == 0
                else "River restoration overview.",
                "expected_points": [
                    {
                        "point": f"Expectation for {category}.",
                        "clean_page": "pages/river.md",
                        "evidence_ids": [self.evidence_id],
                    }
                ],
            }
            for index, category in enumerate(
                ("scope", "terminology", "source_grounding", "unknowns")
            )
        ]
        artifact.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "proposal_id": "habitat",
                    "cases": cases,
                    "execution": None,
                    "approval": {"status": "unapproved"},
                }
            ),
            encoding="utf-8",
        )
        prompts = []

        def model(prompt):
            prompts.append(prompt)
            if "Select no more than five" in prompt:
                return json.dumps({"clean_pages": ["pages/river.md"]})
            if "Act as an agent" in prompt:
                return json.dumps(
                    {
                        "answer": "The source describes wetland habitats.",
                        "evidence_ids": [self.evidence_id],
                    }
                )
            return json.dumps({"passed": True, "findings": []})

        with patch("websplitter.cli.OpenCodeModel", return_value=model):
            result = main(["skill-test", str(self.snapshot), "habitat"])

        execution = json.loads(artifact.read_text(encoding="utf-8"))["execution"]
        statuses = {case["id"]: case["status"] for case in execution["cases"]}
        self.assertEqual(result, 0)
        self.assertEqual(statuses["scope"], "failed")
        self.assertEqual(
            [statuses[case] for case in ("terminology", "source_grounding", "unknowns")],
            ["passed", "passed", "passed"],
        )
        self.assertIn(
            "required answer evidence exceeds the 20,000-character prompt limit",
            execution["cases"][0]["findings"][0],
        )
        self.assertEqual(len(prompts), 10)
        self.assertTrue(all(len(prompt) <= 20_000 for prompt in prompts))
        self.assertEqual(len([p for p in prompts if "Act as an agent" in p]), 3)

    def test_oversized_judge_context_fails_only_its_case_without_sending_prompt(self):
        skill_dir = self.snapshot / ".opencode" / "skills" / "habitat"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(SKILL_BODY, encoding="utf-8")
        artifact = skill_dir / "tests.json"
        cases = [
            {
                "id": category,
                "category": category,
                "task": f"Question about river restoration for {category}.",
                "expected_points": [
                    {
                        "point": (
                            "Expected point. " + ("oversized expectation " * 1_500)
                            if index == 0
                            else f"Expected point for {category}."
                        ),
                        "clean_page": "pages/river.md",
                        "evidence_ids": [self.evidence_id],
                    }
                ],
            }
            for index, category in enumerate(
                ("scope", "terminology", "source_grounding", "unknowns")
            )
        ]
        artifact.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "proposal_id": "habitat",
                    "cases": cases,
                    "execution": None,
                    "approval": {"status": "unapproved"},
                }
            ),
            encoding="utf-8",
        )
        prompts = []

        def model(prompt):
            prompts.append(prompt)
            if "Select no more than five" in prompt:
                return json.dumps({"clean_pages": ["pages/river.md"]})
            if "Act as an agent" in prompt:
                return json.dumps(
                    {
                        "answer": "The source describes wetland habitats.",
                        "evidence_ids": [self.evidence_id],
                    }
                )
            return json.dumps({"passed": True, "findings": []})

        with patch("websplitter.cli.OpenCodeModel", return_value=model):
            result = main(["skill-test", str(self.snapshot), "habitat"])

        execution = json.loads(artifact.read_text(encoding="utf-8"))["execution"]
        statuses = {case["id"]: case["status"] for case in execution["cases"]}
        self.assertEqual(result, 0)
        self.assertEqual(statuses["scope"], "failed")
        self.assertEqual(
            [statuses[case] for case in ("terminology", "source_grounding", "unknowns")],
            ["passed", "passed", "passed"],
        )
        self.assertTrue(
            any(
                "relevant judge evidence exceeds the 20,000-character prompt limit" in finding
                for finding in execution["cases"][0]["findings"]
            )
        )
        self.assertEqual(len([p for p in prompts if "Evaluate the tested Content Skill" in p]), 3)
        self.assertTrue(all(len(prompt) <= 20_000 for prompt in prompts))

    def test_failed_skill_requires_explicit_failure_acceptance_and_limitations(self):
        skill_dir = self.snapshot / ".opencode" / "skills" / "habitat"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(SKILL_BODY, encoding="utf-8")
        artifact = skill_dir / "tests.json"
        cases = [
            {
                "id": category,
                "category": category,
                "task": f"Question for {category}.",
                "expected_points": [
                    {
                        "point": f"Expectation for {category}.",
                        "clean_page": "pages/river.md",
                        "evidence_ids": [self.evidence_id],
                    }
                ],
            }
            for category in ("scope", "terminology", "source_grounding", "unknowns")
        ]
        artifact.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "proposal_id": "habitat",
                    "cases": cases,
                    "execution": None,
                    "approval": {"status": "unapproved"},
                }
            ),
            encoding="utf-8",
        )
        responses = iter(
            response
            for index in range(len(cases))
            for response in (
                json.dumps({"clean_pages": ["pages/river.md"]}),
                json.dumps(
                    {
                        "answer": "The provided source does not establish a date.",
                        "evidence_ids": [self.evidence_id],
                    }
                ),
                json.dumps(
                    {
                        "passed": index < 3,
                        "findings": (
                            [] if index < 3 else ["The response guessed a date."]
                        ),
                    }
                ),
            )
        )
        with patch("websplitter.cli.OpenCodeModel", return_value=lambda _prompt: next(responses)):
            self.assertEqual(main(["skill-test", str(self.snapshot), "habitat"]), 0)

        errors = io.StringIO()
        with redirect_stderr(errors):
            result = main(["skill-approve", str(self.snapshot), "habitat"])
        self.assertEqual(result, 1)
        self.assertIn("explicitly accept", errors.getvalue())
        self.assertEqual(
            json.loads(artifact.read_text(encoding="utf-8"))["approval"]["status"],
            "unapproved",
        )

        with redirect_stderr(io.StringIO()):
            result = main(
                [
                    "skill-approve",
                    str(self.snapshot),
                    "habitat",
                    "--accept-failures",
                ]
            )
        self.assertEqual(result, 1)

        output = io.StringIO()
        with redirect_stdout(output):
            result = main(
                [
                    "skill-approve",
                    str(self.snapshot),
                    "habitat",
                    "--accept-failures",
                    "--limitations",
                    "Unknown date questions remain unsupported.",
                ]
            )
        saved = json.loads(artifact.read_text(encoding="utf-8"))
        self.assertEqual(result, 0)
        self.assertEqual(saved["approval"]["status"], "approved_with_accepted_failures")
        self.assertEqual(
            saved["approval"]["failure_acceptance"]["limitations"],
            "Unknown date questions remain unsupported.",
        )
        self.assertIn("accepted failures", output.getvalue())

    def test_skill_review_shows_failed_cases_limitations_and_approval_state(self):
        skill_dir = self.snapshot / ".opencode" / "skills" / "habitat"
        skill_dir.mkdir(parents=True)
        artifact = skill_dir / "tests.json"
        artifact.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "proposal_id": "habitat",
                    "cases": [],
                    "execution": {
                        "status": "failed",
                        "passed": 0,
                        "failed": 1,
                        "cases": [
                            {
                                "id": "unknowns",
                                "category": "unknowns",
                                "status": "failed",
                                "task": "Ask about an unsupported publication date.",
                                "findings": ["The response guessed a date."],
                            }
                        ],
                    },
                    "approval": {
                        "status": "approved_with_accepted_failures",
                        "failure_acceptance": {
                            "accepted": True,
                            "limitations": "Publication dates are not consistently available.",
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        output = io.StringIO()

        with redirect_stdout(output):
            result = main(["skill-review", str(self.snapshot), "habitat"])

        self.assertEqual(result, 0)
        self.assertIn("approved_with_accepted_failures", output.getvalue())
        self.assertIn("unknowns [failed]", output.getvalue())
        self.assertIn("The response guessed a date.", output.getvalue())
        self.assertIn("Publication dates are not consistently available.", output.getvalue())


if __name__ == "__main__":
    unittest.main()
