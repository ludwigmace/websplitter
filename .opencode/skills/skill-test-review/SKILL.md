---
name: skill-test-review
description: Propose, review, run, and inspect Skill Tests for an existing Content Skill.
---

# Test and Review a Content Skill

Use this stage for an existing generated Content Skill. Ask for its approved proposal
ID and Crawl Snapshot. Model processing may send crawled content to the configured
provider and is not guaranteed local-only; remind the developer to review the provider's
data-handling terms.

Propose editable cases, then ask the developer to inspect and edit `tests.json` before
execution:

```sh
python -m websplitter skill-tests workspace/run-001 wetland-guidance
```

Run the reviewed Skill Tests and inspect outcomes and approval state:

```sh
python -m websplitter skill-test workspace/run-001 wetland-guidance
python -m websplitter skill-review workspace/run-001 wetland-guidance
```

Check source-backed expectations, scope, terminology, grounding, unknown handling, and
known limitations. Test failures block approval by default. Only after tests run,
support the developer in approving through the existing gate:

```sh
python -m websplitter skill-approve workspace/run-001 wetland-guidance
```

Accept failures only when the developer explicitly chooses `--accept-failures` and
provides recorded limitations. If the Skill, sources, or cases change, rerun tests.
