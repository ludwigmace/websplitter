import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from websplitter.summaries import generate_page_summaries


class PageSummaryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.snapshot = Path(self.temp_dir.name)
        pages = self.snapshot / "pages"
        pages.mkdir()
        self.source_url = "https://example.test/river"
        (pages / "river.md").write_text(
            "# River restoration\n\nProtect wetland habitats.\n", encoding="utf-8"
        )
        (pages / "river.metadata.json").write_text(
            json.dumps({"source_url": self.source_url, "title": "River restoration"}),
            encoding="utf-8",
        )
        self.asset_url = "https://example.test/assets/river-map.png"
        (self.snapshot / "assets.json").write_text(
            json.dumps(
                [
                    {
                        "source_page_url": self.source_url,
                        "url": self.asset_url,
                        "filename": "river-map.png",
                        "media_type": "image/png",
                        "path": "assets/river-map.png",
                        "alt": "Map of the Willow River watershed",
                    }
                ]
            ),
            encoding="utf-8",
        )
        (self.snapshot / "snapshot.json").write_text(
            json.dumps({"source_url": self.source_url}), encoding="utf-8"
        )

    def test_summaries_are_saved_with_supported_claims_and_page_asset_evidence(self):
        model_responses = [
            {
                "summary": {
                    "text": "The page describes protecting wetland habitats along the Willow River.",
                    "evidence": ["page:https://example.test/river#L1", "page:https://example.test/river#L3"],
                },
                "observations": {
                    "topic": {
                        "value": "River habitat restoration",
                        "evidence": ["page:https://example.test/river#L1", "page:https://example.test/river#L3"],
                    },
                    "audience": {"value": None, "evidence": []},
                    "page_type": {"value": "Informational page", "evidence": ["page:https://example.test/river#L1"]},
                    "tasks": [],
                    "named_entities": [
                        {
                            "value": "Willow River",
                            "evidence": ["asset:https://example.test/assets/river-map.png"],
                        }
                    ],
                },
            }
        ]
        prompts = []

        def model(prompt):
            prompts.append(prompt)
            return json.dumps(model_responses.pop(0))

        result = generate_page_summaries(
            self.snapshot, model, provider="configured test provider"
        )

        saved = json.loads(result.read_text(encoding="utf-8"))
        page = saved["pages"][0]
        self.assertEqual(page["source_url"], self.source_url)
        self.assertEqual(
            page["summary"]["text"],
            "The page describes protecting wetland habitats along the Willow River.",
        )
        self.assertEqual(page["observations"]["audience"]["value"], None)
        self.assertEqual(page["observations"]["tasks"], [])
        self.assertEqual(page["issues"], [])
        self.assertIn("Map of the Willow River watershed", prompts[0])
        self.assertIn("asset:https://example.test/assets/river-map.png", prompts[0])
        self.assertEqual(saved["processing"]["provider"], "configured test provider")
        self.assertIn("Crawled content may be sent", saved["processing"]["notice"])
        self.assertIn("not guaranteed to be local-only", saved["processing"]["notice"])

    def test_unsupported_claims_become_unknown_and_problems_are_flagged_without_approval(self):
        response = {
            "summary": {"text": "It was founded in 1842.", "evidence": []},
            "observations": {
                "topic": {"value": "Ancient history", "evidence": ["page:invented#L4"]},
                "audience": {"value": None, "evidence": []},
                "page_type": {"value": "Guide", "evidence": ["page:https://example.test/river#L1"]},
                "tasks": [{"value": "Apply for a permit", "evidence": []}],
                "named_entities": [],
            },
        }

        result = generate_page_summaries(
            self.snapshot, lambda _prompt: json.dumps(response), provider="OpenCode"
        )

        page = json.loads(result.read_text(encoding="utf-8"))["pages"][0]
        self.assertEqual(page["summary"]["text"], "")
        self.assertIsNone(page["observations"]["topic"]["value"])
        self.assertEqual(page["observations"]["tasks"], [])
        self.assertTrue(any("no supporting evidence" in issue for issue in page["issues"]))
        self.assertTrue(any("unavailable evidence" in issue for issue in page["issues"]))
        self.assertTrue(any("summary" in issue for issue in page["issues"]))
        self.assertFalse(any("approval" in field for field in page))

    def test_every_clean_page_in_the_snapshot_gets_a_separate_summary(self):
        pages = self.snapshot / "pages" / "stories"
        pages.mkdir()
        story_url = "https://example.test/river/history"
        (pages / "history.md").write_text("# River history\n\nThe river was surveyed.\n", encoding="utf-8")
        (pages / "history.metadata.json").write_text(
            json.dumps({"source_url": story_url}), encoding="utf-8"
        )
        response = {
            "summary": {
                "text": "The page covers river history.",
                "evidence": [f"page:{story_url}#L1"],
            },
            "observations": {
                "topic": {"value": "River history", "evidence": [f"page:{story_url}#L1"]},
                "audience": {"value": None, "evidence": []},
                "page_type": {"value": None, "evidence": []},
                "tasks": [],
                "named_entities": [],
            },
        }
        generated_for = []

        def model(prompt):
            generated_for.append(prompt)
            return json.dumps(response)

        result = generate_page_summaries(self.snapshot, model, provider="configured provider")

        pages_by_path = {
            page["clean_page"]: page
            for page in json.loads(result.read_text(encoding="utf-8"))["pages"]
        }
        self.assertEqual(len(generated_for), 2)
        self.assertEqual(
            set(pages_by_path),
            {"pages/river.md", "pages/stories/history.md"},
        )
        self.assertEqual(
            pages_by_path["pages/stories/history.md"]["summary"]["text"],
            "The page covers river history.",
        )
        self.assertEqual(
            pages_by_path["pages/river.md"]["summary"]["text"],
            "",
        )
        self.assertTrue(pages_by_path["pages/river.md"]["issues"])

    def test_asset_without_descriptive_metadata_cannot_support_a_claim(self):
        assets = json.loads((self.snapshot / "assets.json").read_text(encoding="utf-8"))
        assets[0].pop("alt")
        (self.snapshot / "assets.json").write_text(json.dumps(assets), encoding="utf-8")
        response = {
            "summary": {
                "text": "The page covers habitat protection.",
                "evidence": ["page:https://example.test/river#L3"],
            },
            "observations": {
                "topic": {"value": "Habitat protection", "evidence": ["page:https://example.test/river#L3"]},
                "audience": {"value": None, "evidence": []},
                "page_type": {"value": None, "evidence": []},
                "tasks": [],
                "named_entities": [
                    {
                        "value": "Willow River",
                        "evidence": ["asset:https://example.test/assets/river-map.png"],
                    }
                ],
            },
        }

        result = generate_page_summaries(
            self.snapshot, lambda _prompt: json.dumps(response), provider="OpenCode"
        )

        page = json.loads(result.read_text(encoding="utf-8"))["pages"][0]
        self.assertEqual(page["observations"]["named_entities"], [])
        self.assertTrue(any("unavailable evidence" in issue for issue in page["issues"]))

    def test_model_failure_is_inspectable_and_does_not_stop_later_pages(self):
        pages = self.snapshot / "pages" / "stories"
        pages.mkdir()
        story_url = "https://example.test/river/history"
        (pages / "history.md").write_text("# River history\n", encoding="utf-8")
        (pages / "history.metadata.json").write_text(
            json.dumps({"source_url": story_url}), encoding="utf-8"
        )
        response = {
            "summary": {
                "text": "The page covers river history.",
                "evidence": [f"page:{story_url}#L1"],
            },
            "observations": {
                "topic": {"value": "River history", "evidence": [f"page:{story_url}#L1"]},
                "audience": {"value": None, "evidence": []},
                "page_type": {"value": None, "evidence": []},
                "tasks": [],
                "named_entities": [],
            },
        }
        calls = 0

        def model(_prompt):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("model provider unavailable")
            return json.dumps(response)

        result = generate_page_summaries(self.snapshot, model, provider="OpenCode")

        pages_by_path = {
            page["clean_page"]: page
            for page in json.loads(result.read_text(encoding="utf-8"))["pages"]
        }
        self.assertIn("model processing failed", pages_by_path["pages/river.md"]["issues"][0])
        self.assertEqual(pages_by_path["pages/river.md"]["summary"]["text"], "")
        self.assertEqual(
            pages_by_path["pages/stories/history.md"]["summary"]["text"],
            "The page covers river history.",
        )

    def test_overlong_summary_is_rejected_and_flagged_for_inspection(self):
        response = {
            "summary": {
                "text": "A detailed description. " * 20,
                "evidence": ["page:https://example.test/river#L1"],
            },
            "observations": {
                "topic": {"value": None, "evidence": []},
                "audience": {"value": None, "evidence": []},
                "page_type": {"value": None, "evidence": []},
                "tasks": [],
                "named_entities": [],
            },
        }

        result = generate_page_summaries(
            self.snapshot, lambda _prompt: json.dumps(response), provider="OpenCode"
        )

        page = json.loads(result.read_text(encoding="utf-8"))["pages"][0]
        self.assertEqual(page["summary"]["text"], "")
        self.assertTrue(any("concise summary" in issue for issue in page["issues"]))


if __name__ == "__main__":
    unittest.main()
