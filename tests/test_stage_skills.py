import unittest
from pathlib import Path

STAGE_COMMANDS = {
    "source-site-capture": "capture",
    "page-summaries": "summarize",
    "site-proposals": "propose",
    "proposal-review": "review",
    "content-skill-generation": "skill",
    "skill-test-review": "skill-test",
}


class StageSkillTests(unittest.TestCase):
    def test_each_cli_stage_has_an_independently_invokable_opencode_skill(self):
        skill_root = Path(__file__).parents[1] / ".opencode" / "skills"
        for skill_name, command in STAGE_COMMANDS.items():
            with self.subTest(skill=skill_name):
                document = (skill_root / skill_name / "SKILL.md").read_text(encoding="utf-8")
                self.assertIn(f"name: {skill_name}", document)
                self.assertIn(f"python -m websplitter {command}", document)
                self.assertIn("Crawl Snapshot", document)

    def test_top_level_workflow_explains_multi_seed_boundary(self):
        workflow = (
            Path(__file__).parents[1]
            / ".opencode"
            / "skills"
            / "website-content-reorganization"
            / "SKILL.md"
        ).read_text(encoding="utf-8")
        self.assertIn("one or more seed URLs in a single Crawl Snapshot", workflow)
        self.assertNotIn("separate run directory and Crawl Snapshot for each seed", workflow)


if __name__ == "__main__":
    unittest.main()
