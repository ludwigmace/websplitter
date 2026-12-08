import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .provenance import archive_revision, artifact_is_current, provenance, status
from .summaries import PROCESSING_NOTICE, page_evidence_context

_LENSES = {"topic", "audience", "task", "journey", "other"}


def _extract_json(response: str) -> dict[str, Any]:
    if not isinstance(response, str):
        raise TypeError("model response must be text")
    candidate = response.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", candidate, re.DOTALL | re.IGNORECASE)
    if fenced:
        candidate = fenced.group(1)
    result = json.loads(candidate)
    if not isinstance(result, dict):
        raise TypeError("model response must be a JSON object")
    return result


def _summary_evidence(page: Any, source_evidence: set[str]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    if not isinstance(page, dict):
        return result
    summary = page.get("summary")
    if (
        isinstance(summary, dict)
        and isinstance(summary.get("text"), str)
        and summary["text"].strip()
    ):
        result["summary"] = _evidence_list(summary.get("evidence")) & source_evidence
    observations = page.get("observations")
    if not isinstance(observations, dict):
        return result
    for field in ("topic", "audience", "page_type"):
        claim = observations.get(field)
        if (
            isinstance(claim, dict)
            and isinstance(claim.get("value"), str)
            and claim["value"].strip()
        ):
            result[f"observations.{field}"] = (
                _evidence_list(claim.get("evidence")) & source_evidence
            )
    for field in ("tasks", "named_entities"):
        claims = observations.get(field)
        if isinstance(claims, list):
            for index, claim in enumerate(claims):
                if (
                    isinstance(claim, dict)
                    and isinstance(claim.get("value"), str)
                    and claim["value"].strip()
                ):
                    result[f"observations.{field}[{index}]"] = (
                        _evidence_list(claim.get("evidence")) & source_evidence
                    )
    return result


def _evidence_list(value: Any) -> set[str]:
    if not isinstance(value, list):
        return set()
    return {item for item in value if isinstance(item, str)}


def _citation_list(
    value: Any, pages: dict[str, dict[str, set[str]]]
) -> list[dict[str, Any]] | None:
    if not isinstance(value, list) or not value:
        return None
    citations: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            return None
        clean_page = item.get("clean_page")
        fields = item.get("page_summary_fields")
        source_evidence = item.get("source_evidence")
        if (
            not isinstance(clean_page, str)
            or clean_page not in pages
            or not isinstance(fields, list)
            or not fields
            or any(not isinstance(field, str) or field not in pages[clean_page] for field in fields)
            or not isinstance(source_evidence, list)
            or not source_evidence
        ):
            return None
        supported_evidence = set().union(*(pages[clean_page][field] for field in fields))
        if any(
            not isinstance(reference, str) or reference not in supported_evidence
            for reference in source_evidence
        ):
            return None
        citations.append(
            {
                "clean_page": clean_page,
                "page_summary_fields": list(dict.fromkeys(fields)),
                "source_evidence": list(dict.fromkeys(source_evidence)),
            }
        )
    return citations


def _claim(value: Any, pages: dict[str, dict[str, set[str]]]) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    text = value.get("text")
    citations = _citation_list(value.get("citations"), pages)
    if not isinstance(text, str) or not text.strip() or citations is None:
        return None
    return {"text": text.strip(), "citations": citations}


def _read_summaries(snapshot: Path) -> tuple[list[dict[str, Any]], dict[str, dict[str, set[str]]]]:
    summary_path = snapshot / "page-summaries.json"
    if not summary_path.is_file():
        raise ValueError("Crawl Snapshot does not contain page-summaries.json")
    data = json.loads(summary_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("pages"), list):
        raise TypeError("page-summaries.json has an invalid structure")
    assets_path = snapshot / "assets.json"
    assets = json.loads(assets_path.read_text(encoding="utf-8")) if assets_path.exists() else []
    if not isinstance(assets, list):
        assets = []
    summaries: dict[str, dict[str, Any]] = {}
    snapshot_root = snapshot.resolve()
    for page in data["pages"]:
        if not isinstance(page, dict) or not isinstance(page.get("clean_page"), str):
            continue
        clean_page = page["clean_page"]
        page_path = (snapshot / clean_page).resolve()
        if not page_path.is_relative_to(snapshot_root) or not page_path.is_file():
            continue
        if clean_page in summaries:
            continue
        summaries[clean_page] = page
    clean_pages = sorted((snapshot / "pages").rglob("*.md"))
    pages = []
    evidence: dict[str, dict[str, set[str]]] = {}
    for path in clean_pages:
        clean_page = path.relative_to(snapshot).as_posix()
        page = summaries.get(
            clean_page,
            {
                "clean_page": clean_page,
                "source_url": "",
                "summary": {"text": "", "evidence": []},
                "observations": {},
                "issues": ["Page Summary is missing."],
            },
        )
        source_url, context, source_ids = page_evidence_context(path, snapshot, assets)
        pages.append(
            {
                "clean_page": clean_page,
                "source_url": source_url,
                "summary": page.get("summary", {}),
                "observations": page.get("observations", {}),
                "issues": page.get("issues", []),
                "source_evidence": context["evidence"],
            }
        )
        evidence[clean_page] = _summary_evidence(page, source_ids)
    return pages, evidence


def _prompt(pages: list[dict[str, Any]]) -> str:
    return (
        "Generate up to three meaningfully distinct Site Proposals using only these Page "
        "Summaries and their cited source evidence. Do not invent page topics, audiences, "
        "tasks, or facts. If the evidence supports fewer coherent proposals, return fewer. "
        "Every rationale, purpose, audience, tradeoff, page assignment reason, and navigation "
        "rationale must cite one or more supported Page Summary claims and their original source "
        "evidence. Include all pages in a proposal, or return them as unplaced with an evidence-"
        "based reason. When a page occurs in multiple proposals, explain the overlap in each "
        "membership. Navigation page paths must be proposal members. The organizing lens kind "
        "must be topic, audience, task, journey, or other. Return one JSON object with shape: "
        '{"proposals":[{"id":"stable-id","name":"name","organizing_lens":{"kind":"topic",'
        '"description":"lens","citations":[citation]},"purpose":claim,"audience":claim,'
        '"rationale":claim,"tradeoffs":claim,"pages":[{"clean_page":"pages/page.md",'
        '"reason":"why included","overlap_explanation":null,"citations":[citation]}],'
        '"navigation":[{"label":"section","pages":["pages/page.md"],"rationale":claim}]}],'
        '"unplaced_pages":[{"clean_page":"pages/page.md","reason":claim}]}. A citation has '
        '{"clean_page":"pages/page.md","page_summary_fields":["summary",'
        '"observations.topic"],"source_evidence":["page:https://example.test/#L1"]}. Cite only '
        "evidence listed by the named Page Summary fields. Use an empty proposals array when "
        "there are no coherent groupings.\n\nPage Summaries:\n"
        f"{json.dumps(pages, ensure_ascii=False)}"
    )


def _validated_proposal(raw: Any, pages: dict[str, dict[str, set[str]]]) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    proposal_id = raw.get("id")
    name = raw.get("name")
    lens = raw.get("organizing_lens")
    if (
        not isinstance(proposal_id, str)
        or not proposal_id.strip()
        or not isinstance(name, str)
        or not name.strip()
        or not isinstance(lens, dict)
        or lens.get("kind") not in _LENSES
    ):
        return None
    description = lens.get("description")
    lens_citations = _citation_list(lens.get("citations"), pages)
    if not isinstance(description, str) or not description.strip() or lens_citations is None:
        return None

    claims = {}
    for field in ("purpose", "audience", "rationale", "tradeoffs"):
        claims[field] = _claim(raw.get(field), pages)
        if claims[field] is None:
            return None

    raw_memberships = raw.get("pages")
    if not isinstance(raw_memberships, list):
        return None
    memberships = []
    seen_pages = set()
    for membership in raw_memberships:
        if not isinstance(membership, dict):
            return None
        clean_page = membership.get("clean_page")
        reason = membership.get("reason")
        overlap = membership.get("overlap_explanation")
        citations = _citation_list(membership.get("citations"), pages)
        if (
            not isinstance(clean_page, str)
            or clean_page not in pages
            or clean_page in seen_pages
            or not isinstance(reason, str)
            or not reason.strip()
            or (overlap is not None and (not isinstance(overlap, str) or not overlap.strip()))
            or citations is None
        ):
            return None
        seen_pages.add(clean_page)
        memberships.append(
            {
                "clean_page": clean_page,
                "reason": reason.strip(),
                "overlap_explanation": overlap.strip() if isinstance(overlap, str) else None,
                "citations": citations,
            }
        )
    if not memberships:
        return None

    raw_navigation = raw.get("navigation")
    if not isinstance(raw_navigation, list) or not raw_navigation:
        return None
    navigation = []
    for section in raw_navigation:
        if not isinstance(section, dict):
            return None
        label = section.get("label")
        destinations = section.get("pages")
        rationale = _claim(section.get("rationale"), pages)
        if (
            not isinstance(label, str)
            or not label.strip()
            or not isinstance(destinations, list)
            or not destinations
            or any(destination not in seen_pages for destination in destinations)
            or rationale is None
        ):
            return None
        navigation.append(
            {
                "label": label.strip(),
                "pages": list(dict.fromkeys(destinations)),
                "rationale": rationale,
            }
        )
    if {page for section in navigation for page in section["pages"]} != seen_pages:
        return None
    return {
        "id": proposal_id.strip(),
        "name": name.strip(),
        "approval": {"status": "unapproved"},
        "organizing_lens": {
            "kind": lens["kind"],
            "description": description.strip(),
            "citations": lens_citations,
        },
        **claims,
        "pages": memberships,
        "navigation": navigation,
    }


def generate_site_proposals(
    snapshot_path: str | Path,
    model: Callable[[str], str],
    *,
    provider: str,
) -> Path:
    """Generate evidence-checked alternative Site Proposals from Page Summaries."""
    snapshot = Path(snapshot_path)
    if not (snapshot / "snapshot.json").is_file() or not (snapshot / "pages").is_dir():
        raise ValueError("path does not contain a Crawl Snapshot")
    summary_path = snapshot / "page-summaries.json"
    if not summary_path.is_file():
        raise ValueError("Crawl Snapshot does not contain page-summaries.json")
    summary_data = json.loads(summary_path.read_text(encoding="utf-8"))
    if isinstance(summary_data, dict) and not artifact_is_current(snapshot, summary_data):
        raise ValueError("Page Summaries are stale; regenerate them with summarize")
    summary_pages, source_evidence = _read_summaries(snapshot)
    issues: list[str] = []
    try:
        generated = _extract_json(model(_prompt(summary_pages)))
        raw_proposals = generated.get("proposals")
        if not isinstance(raw_proposals, list):
            raw_proposals = []
            issues.append("proposal list is missing or malformed")
        proposals = []
        seen_signatures = set()
        seen_ids = set()
        for raw in raw_proposals:
            proposal = _validated_proposal(raw, source_evidence)
            if proposal is None:
                issues.append("a proposal was rejected because it was incomplete or unsupported")
                continue
            if proposal["id"] in seen_ids:
                issues.append(f"duplicate proposal id was rejected: {proposal['id']}")
                continue
            signature = (
                proposal["organizing_lens"]["kind"],
                " ".join(proposal["organizing_lens"]["description"].casefold().split()),
                tuple(sorted(item["clean_page"] for item in proposal["pages"])),
            )
            if signature in seen_signatures:
                issues.append("a duplicate Site Proposal was rejected")
                continue
            seen_ids.add(proposal["id"])
            seen_signatures.add(signature)
            proposals.append(proposal)
            if len(proposals) == 3:
                if len(raw_proposals) > 3:
                    issues.append("proposals beyond the maximum of three were ignored")
                break

        raw_unplaced = generated.get("unplaced_pages", [])
        if not isinstance(raw_unplaced, list):
            raw_unplaced = []
            issues.append("unplaced page list is malformed")
    except (
        json.JSONDecodeError,
        TypeError,
        ValueError,
        OSError,
        RuntimeError,
        TimeoutError,
    ) as error:
        proposals = []
        raw_unplaced = []
        issues.append(f"proposal generation failed: {error}")

    occurrence_count: dict[str, int] = {}
    for proposal in proposals:
        for membership in proposal["pages"]:
            occurrence_count[membership["clean_page"]] = (
                occurrence_count.get(membership["clean_page"], 0) + 1
            )
    retained_proposals = []
    for proposal in proposals:
        if any(
            occurrence_count[membership["clean_page"]] > 1 and not membership["overlap_explanation"]
            for membership in proposal["pages"]
        ):
            issues.append(f"unexplained overlap caused proposal {proposal['id']} to be removed")
            continue
        retained_proposals.append(proposal)
    proposals = retained_proposals

    memberships = {item["clean_page"] for proposal in proposals for item in proposal["pages"]}
    unplaced: dict[str, dict[str, Any]] = {}
    for item in raw_unplaced:
        if not isinstance(item, dict):
            issues.append("an unplaced page entry was rejected")
            continue
        clean_page = item.get("clean_page")
        reason = _claim(item.get("reason"), source_evidence)
        if not isinstance(clean_page, str) or clean_page not in source_evidence or reason is None:
            issues.append(
                "an unplaced page entry was rejected because it was incomplete or unsupported"
            )
            continue
        if clean_page in memberships:
            issues.append(f"assigned page was also marked unplaced: {clean_page}")
            continue
        unplaced[clean_page] = {"clean_page": clean_page, "reason": reason}
    for page in summary_pages:
        clean_page = page["clean_page"]
        if clean_page not in memberships and clean_page not in unplaced:
            unplaced[clean_page] = {
                "clean_page": clean_page,
                "reason": {
                    "text": "No source-supported proposal assignment was generated.",
                    "citations": [],
                },
            }
    destination = snapshot / "site-proposals.json"
    archive_revision(snapshot, destination, "site-proposals")
    destination.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "provenance": provenance(snapshot, ["page-summaries.json"]),
                "processing": {"provider": provider, "notice": PROCESSING_NOTICE},
                "source_page_summaries": "page-summaries.json",
                "proposals": [proposal for proposal in proposals if proposal["pages"]],
                "unplaced_pages": list(unplaced.values()),
                "issues": issues,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    return destination


def read_site_proposals(snapshot_path: str | Path) -> dict[str, Any]:
    """Read the editable Site Proposal artifact from a Crawl Snapshot."""
    artifact = Path(snapshot_path) / "site-proposals.json"
    if not artifact.is_file():
        raise ValueError("Crawl Snapshot does not contain site-proposals.json")
    data = json.loads(artifact.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("proposals"), list):
        raise TypeError("site-proposals.json has an invalid structure")
    if any(not isinstance(proposal, dict) for proposal in data["proposals"]):
        raise TypeError("site-proposals.json contains an invalid Site Proposal")
    data["artifact_status"] = status(Path(snapshot_path), data)
    return data


def approve_site_proposals(snapshot_path: str | Path, proposal_ids: list[str]) -> Path:
    """Approve the selected Site Proposals and leave all others unapproved."""
    if not proposal_ids:
        raise ValueError("select at least one Site Proposal to approve")
    data = read_site_proposals(snapshot_path)
    if data["artifact_status"] == "stale":
        raise ValueError("Site Proposals are stale; regenerate them before approval")
    data.pop("artifact_status", None)
    proposals = data["proposals"]
    available_ids = {
        proposal.get("id") for proposal in proposals if isinstance(proposal.get("id"), str)
    }
    unknown_ids = set(proposal_ids) - available_ids
    if unknown_ids:
        raise ValueError(f"unknown Site Proposal id(s): {', '.join(sorted(unknown_ids))}")

    selected_ids = set(proposal_ids)
    for proposal in proposals:
        proposal["approval"] = {
            "status": "approved" if proposal.get("id") in selected_ids else "unapproved"
        }

    artifact = Path(snapshot_path) / "site-proposals.json"
    archive_revision(Path(snapshot_path), artifact, "site-proposals")
    artifact.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return artifact


def require_approved_site_proposal(
    snapshot_path: str | Path, proposal_id: str
) -> dict[str, Any]:
    """Return one approved proposal or refuse access before downstream generation."""
    data = read_site_proposals(snapshot_path)
    if data["artifact_status"] == "stale":
        raise ValueError("Site Proposal is stale; regenerate it before Content Skill generation")
    proposal = next(
        (item for item in data["proposals"] if item.get("id") == proposal_id),
        None,
    )
    if proposal is None:
        raise ValueError(f"unknown Site Proposal id: {proposal_id}")
    approval = proposal.get("approval")
    if not isinstance(approval, dict) or approval.get("status") != "approved":
        raise ValueError(
            f"Site Proposal {proposal_id} is unapproved; approve it before Content Skill generation"
        )
    return proposal
