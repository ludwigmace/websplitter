import hashlib
import json
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .proposals import require_approved_site_proposal
from .provenance import archive_revision, provenance
from .summaries import page_evidence_context

_REQUIRED_SECTIONS = (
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
)


def _skill_name(proposal_id: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", proposal_id.casefold()).strip("-")
    if not slug:
        slug = "site-proposal"
    if slug != proposal_id or len(slug) > 64:
        suffix = hashlib.sha256(proposal_id.encode("utf-8")).hexdigest()[:8]
        slug = f"{slug[:55].rstrip('-')}-{suffix}"
    return slug[:64]


def _proposal_sources(
    snapshot: Path, proposal: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    members = proposal.get("pages")
    if not isinstance(members, list) or not members:
        raise ValueError("approved Site Proposal has no Clean Page references")

    root = snapshot.resolve()
    summaries_path = root / "page-summaries.json"
    summaries: dict[str, dict[str, Any]] = {}
    if summaries_path.is_file():
        summary_data = json.loads(summaries_path.read_text(encoding="utf-8"))
        if isinstance(summary_data, dict) and isinstance(summary_data.get("pages"), list):
            summaries = {
                item["clean_page"]: item
                for item in summary_data["pages"]
                if isinstance(item, dict) and isinstance(item.get("clean_page"), str)
            }

    assets_path = root / "assets.json"
    assets = json.loads(assets_path.read_text(encoding="utf-8")) if assets_path.is_file() else []
    assets = [asset for asset in assets if isinstance(asset, dict)] if isinstance(assets, list) else []

    sources: list[dict[str, Any]] = []
    references: list[dict[str, Any]] = []
    seen: set[str] = set()
    for member in members:
        if not isinstance(member, dict):
            continue
        clean_page = member.get("clean_page")
        if not isinstance(clean_page, str) or clean_page in seen:
            continue
        seen.add(clean_page)
        page_path = (root / clean_page).resolve()
        if not page_path.is_relative_to(root) or not page_path.is_file():
            raise ValueError(f"Site Proposal references an unavailable Clean Page: {clean_page}")

        source_url, context, _ = page_evidence_context(page_path, root, assets)
        summary = summaries.get(clean_page, {})
        sources.append(
            {
                "clean_page": clean_page,
                "source_url": source_url,
                "page_summary": summary.get("summary", {}),
                "observations": summary.get("observations", {}),
                "evidence": context["evidence"],
            }
        )
        references.append(
            {
                "clean_page": clean_page,
                "source_url": source_url,
                "evidence_ids": [
                    item["id"]
                    for item in context["evidence"]
                    if isinstance(item.get("id"), str)
                ],
            }
        )

    if not sources:
        raise ValueError("approved Site Proposal has no usable Clean Page references")
    return sources, references


def _prompt(proposal: dict[str, Any], sources: list[dict[str, Any]]) -> str:
    headings = "\n".join(f"## {section}" for section in _REQUIRED_SECTIONS)
    return (
        "Create the body of an OpenCode Content Skill for this approved Site Proposal. "
        "Use only the proposal and source evidence below. Write practical, specific guidance "
        "for understanding, classifying, answering questions about, and authoring content. "
        "Cover the proposal's purpose, audience, scope, exclusions, content types, organization, "
        "terminology, evidence sources, task guidance, and uncertainty rules. Do not prescribe "
        "visual design, branding, frontend implementation, or website code. Do not copy Clean "
        "Pages into the instructions; tell the agent to consult the referenced Clean Pages and "
        "cite source evidence. State that claims must be grounded in evidence and unknowns must "
        "remain unknown. Do not claim that processing is local-only. Return Markdown with "
        "exactly these level-two section headings:\n"
        f"{headings}\n\n"
        f"Approved Site Proposal:\n{json.dumps(proposal, ensure_ascii=False)}\n\n"
        "Supporting Clean Page evidence:\n"
        f"{json.dumps(sources, ensure_ascii=False)}"
    )


def _validate_body(body: str) -> str:
    if not isinstance(body, str) or not body.strip():
        raise ValueError("model returned an empty Content Skill")
    missing = [
        section
        for section in _REQUIRED_SECTIONS
        if not re.search(rf"(?im)^##\s+{re.escape(section)}\s*$", body)
    ]
    if missing:
        raise ValueError(
            "model returned an incomplete Content Skill; missing sections: "
            + ", ".join(missing)
        )
    sections = {
        section: re.search(
            rf"(?ims)^##\s+{re.escape(section)}\s*$\n(.*?)(?=^##\s|\Z)",
            body,
        )
        for section in _REQUIRED_SECTIONS
    }
    empty = [
        section
        for section, match in sections.items()
        if match is None or not match.group(1).strip()
    ]
    if empty:
        raise ValueError(
            "model returned empty Content Skill sections: " + ", ".join(empty)
        )
    task_guidance = sections["Task guidance"]
    assert task_guidance is not None
    if not all(
        task in task_guidance.group(1).casefold()
        for task in ("understand", "classify", "answer", "author")
    ):
        raise ValueError(
            "model returned Task guidance without understanding, classification, "
            "question-answering, and authoring tasks"
        )
    exclusions = sections["Exclusions"]
    assert exclusions is not None
    exclusions_text = exclusions.group(1).casefold()
    if not all(
        re.search(
            rf"\b(?:do not|don't|not|exclude|excluding|outside)\b.{{0,100}}\b{term}\b",
            exclusions_text,
            re.DOTALL,
        )
        for term in ("visual", "frontend")
    ):
        raise ValueError(
            "model returned Exclusions without excluding visual design and frontend work"
        )
    skill_guidance = body[: exclusions.start()] + body[exclusions.end() :]
    presentation_instructions = re.search(
        r"\b(?:implement|build|design|style|create|develop|write|configure|specify|use)\b"
        r".{0,80}\b(?:visual design|frontend|react|css|html|javascript|layout|typography|"
        r"color palette)\b",
        skill_guidance,
        re.IGNORECASE | re.DOTALL,
    )
    if presentation_instructions:
        raise ValueError(
            "model returned visual or frontend implementation guidance outside Exclusions"
        )
    return body.strip()


def _references_markdown(skill_dir: Path, references: list[dict[str, Any]]) -> str:
    lines = [
        "# Supporting Clean Pages and evidence",
        "",
        (
            "Use these original Clean Pages as references; their content is not copied into "
            "the Content Skill instructions."
        ),
        "",
    ]
    for reference in references:
        clean_page = reference["clean_page"]
        relative_link = Path(
            os.path.relpath(skill_dir.parent.parent.parent / clean_page, skill_dir)
        ).as_posix()
        lines.extend(
            [
                f"## {clean_page}",
                "",
                f"- Clean Page: [{clean_page}]({relative_link})",
                f"- Source: {reference['source_url'] or 'unknown'}",
                "- Evidence IDs:",
            ]
        )
        evidence_ids = reference["evidence_ids"]
        if evidence_ids:
            lines.extend(f"  - `{evidence_id}`" for evidence_id in evidence_ids)
        else:
            lines.append("  - No line-level evidence was available.")
        lines.append("")
    return "\n".join(lines)


def generate_content_skill(
    snapshot_path: str | Path,
    proposal_id: str,
    model: Callable[[str], str],
) -> Path:
    """Generate an OpenCode Content Skill for one approved Site Proposal."""
    snapshot = Path(snapshot_path)
    proposal = require_approved_site_proposal(snapshot, proposal_id)
    sources, references = _proposal_sources(snapshot, proposal)
    body = _validate_body(model(_prompt(proposal, sources)))

    skill_dir = snapshot / ".opencode" / "skills" / _skill_name(proposal_id)
    archive_revision(snapshot, skill_dir, f"skills/{_skill_name(proposal_id)}")
    skill_dir.mkdir(parents=True, exist_ok=True)
    reference_dir = skill_dir / "references"
    reference_dir.mkdir(exist_ok=True)
    skill_path = skill_dir / "SKILL.md"
    description = f"Content expertise for the approved Site Proposal: {proposal['name']}."
    skill_path.write_text(
        "---\n"
        f"name: {json.dumps(_skill_name(proposal_id))}\n"
        f"description: {json.dumps(description, ensure_ascii=False)}\n"
        "---\n\n"
        f"{body}\n\n"
        "Consult [references/sources.md](references/sources.md) for links to supporting "
        "Clean Pages and their source evidence IDs. Use those original sources to verify "
        "claims instead of treating generated summaries as primary evidence.\n\n"
        "Provider processing notice: source content was sent to the model provider "
        "configured for OpenCode during generation; processing is not guaranteed to be "
        "local-only.\n",
        encoding="utf-8",
    )
    (reference_dir / "sources.md").write_text(
        _references_markdown(skill_dir, references),
        encoding="utf-8",
    )
    (skill_dir / "provenance.json").write_text(
        json.dumps(
            provenance(snapshot, ["site-proposals.json"]),
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    return skill_path
