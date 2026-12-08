---
name: content-skill-generation
description: Generate a Content Skill for an approved Site Proposal in an existing Crawl Snapshot.
---

# Generate a Content Skill

Use this stage after the developer has approved a Site Proposal. Ask for the existing
Crawl Snapshot and exact approved proposal ID. The CLI enforces approval; do not bypass
that guard or generate a Skill from a merely proposed direction.

Crawled content and source evidence may be sent to the configured model provider;
processing is not guaranteed to be local-only. Remind the developer to check the
provider's data-handling terms.

Run the existing CLI:

```sh
python -m websplitter skill workspace/run-001 wetland-guidance
```

Inspect `.opencode/skills/<proposal-id>/SKILL.md`, `references/sources.md`, and
provenance. Confirm the Skill is content expertise, cites Clean Pages rather than
copying the corpus into its instructions, and does not claim to implement visual design.
Use the Skill Test stage before seeking Skill approval.
