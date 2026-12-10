import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .json_response import parse_json_object
from .provenance import archive_revision, artifact_is_current, provenance, status
from .summaries import PROCESSING_NOTICE, page_evidence_context

_LENSES = {"topic", "audience", "task", "journey", "other"}
MAX_PROMPT_CHARACTERS = 20_000
MAX_INTERMEDIATE_SUMMARY_CHARACTERS = 1_000
MAX_INTERMEDIATE_CITATIONS = 8


def _extract_json(response: str) -> dict[str, Any]:
    return parse_json_object(response)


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


def _prompt(pages: list[dict[str, Any]], max_subsites: int = 6) -> str:
    catalog = [
        {
            key: page[key]
            for key in ("clean_page", "source_url", "summary", "observations", "issues")
            if key in page
        }
        for page in pages
    ]
    return (
        "Discover one coordinated set of Proposed Subsite concepts from this compact Page "
        "Summary catalog. Do not generate competing alternative sets. Do not invent topics, "
        "audiences, tasks, or facts. Return no more than "
        f"{max_subsites} concepts; this is a ceiling and fewer are acceptable. Each concept "
        "must contain id, name, organizing_lens, purpose, audience, rationale, and tradeoffs. "
        "The organizing_lens kind must be topic, audience, task, journey, or other. Every claim "
        "must cite supported Page Summary fields and their original source evidence. Do not "
        "assign pages or write navigation in this discovery step. Return one JSON object with "
        'shape {"subsites":[{"id":"stable-id","name":"name",'
        '"organizing_lens":{"kind":"topic","description":"lens","citations":[citation]},'
        '"purpose":claim,"audience":claim,"rationale":claim,"tradeoffs":claim}]}. A citation '
        'has {"clean_page":"pages/page.md","page_summary_fields":["summary",'
        '"observations.topic"],"source_evidence":["page:https://example.test/#L1"]}. Cite only '
        "evidence listed by the named Page Summary fields.\n\nPage Summary catalog:\n"
        f"{json.dumps(catalog, ensure_ascii=False)}"
    )


def _map_prompt(pages: list[dict[str, Any]]) -> str:
    catalog = [
        {
            key: page[key]
            for key in ("clean_page", "source_url", "summary", "observations", "issues")
            if key in page
        }
        for page in pages
    ]
    return (
        "Map these Page Summary pages into one concise, evidence-based topic summary. Preserve "
        "every input Clean Page path exactly once in clean_pages. Do not invent claims or "
        "citations. Return JSON with shape "
        '{"clean_pages":["pages/page.md"],"summary":"concise summary",'
        '"citations":[citation]}. Citations must use the original Clean Page path, supported '
        "Page Summary fields, and their listed source evidence. Include at most "
        f"{MAX_INTERMEDIATE_CITATIONS} representative citations.\n\nPage Summary batch:\n"
        f"{json.dumps(catalog, ensure_ascii=False)}"
    )


def _reduce_prompt(groups: list[dict[str, Any]]) -> str:
    return (
        "Reduce these mapped Page Summary groups to concise, evidence-based topic summaries. "
        "Preserve every represented Clean Page path exactly once across the output. Do not "
        "invent claims or citations; retain only supported representative citations from the "
        "input. Return JSON with shape "
        '{"clean_pages":["pages/page.md"],"summary":"concise summary",'
        '"citations":[citation]}. Include at most '
        f"{MAX_INTERMEDIATE_CITATIONS} representative citations.\n\n"
        "Mapped Page Summary groups:\n"
        f"{json.dumps(groups, ensure_ascii=False)}"
    )


def _mapped_discovery_prompt(groups: list[dict[str, Any]], max_subsites: int) -> str:
    return (
        "Discover one coordinated set of Proposed Subsite concepts from these bounded, "
        "evidence-based Page Summary map/reduce summaries. Do not generate competing alternative "
        "sets. Do not invent topics, audiences, tasks, or facts. Return no more than "
        f"{max_subsites} concepts; this is a ceiling and fewer are acceptable. Each concept "
        "must contain id, name, organizing_lens, purpose, audience, rationale, and tradeoffs. "
        "The organizing_lens kind must be topic, audience, task, journey, or other. Every claim "
        "must cite supported original Page Summary fields and source evidence included in the "
        "summaries. Use only Clean Page paths listed in the summaries. Do not assign pages or "
        "write navigation. Return one JSON object with shape "
        '{"subsites":[{"id":"stable-id","name":"name",'
        '"organizing_lens":{"kind":"topic","description":"lens","citations":[citation]},'
        '"purpose":claim,"audience":claim,"rationale":claim,"tradeoffs":claim}]}. A citation '
        'has {"clean_page":"pages/page.md","page_summary_fields":["summary",'
        '"observations.topic"],"source_evidence":["page:https://example.test/#L1"]}.\n\n'
        "Reduced Page Summary groups:\n"
        f"{json.dumps(groups, ensure_ascii=False)}"
    )


def _validated_summary_group(
    raw: Any,
    expected_paths: set[str],
    evidence: dict[str, dict[str, set[str]]],
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise TypeError("response is not an object")
    clean_pages = raw.get("clean_pages")
    summary = raw.get("summary")
    raw_citations = raw.get("citations", [])
    if (
        not isinstance(clean_pages, list)
        or any(not isinstance(path, str) for path in clean_pages)
        or len(clean_pages) != len(set(clean_pages))
        or set(clean_pages) != expected_paths
        or not isinstance(summary, str)
        or not summary.strip()
        or len(summary) > MAX_INTERMEDIATE_SUMMARY_CHARACTERS
        or not isinstance(raw_citations, list)
        or len(raw_citations) > MAX_INTERMEDIATE_CITATIONS
    ):
        raise ValueError(
            "response omitted Clean Page paths or exceeded the summary limits "
            f"(paths={len(clean_pages) if isinstance(clean_pages, list) else 'invalid'}, "
            f"expected={len(expected_paths)}, "
            f"summary={len(summary) if isinstance(summary, str) else 'invalid'}, "
            f"citations={len(raw_citations) if isinstance(raw_citations, list) else 'invalid'})"
        )
    citations = _citation_list(raw_citations, evidence) if raw_citations else []
    if citations is None or any(item["clean_page"] not in expected_paths for item in citations):
        raise ValueError("response contained unsupported or unrelated citations")
    return {
        "clean_pages": clean_pages,
        "summary": summary.strip(),
        "citations": citations,
    }


def _discover_from_oversized_catalog(
    pages: list[dict[str, Any]],
    max_subsites: int,
    model: Callable[[str], str],
    evidence: dict[str, dict[str, set[str]]],
) -> dict[str, Any]:
    page_batches = _bounded_batches(pages, _map_prompt)
    groups = []
    for batch in page_batches:
        try:
            mapped = _extract_json(model(_map_prompt(batch)))
            groups.append(
                _validated_summary_group(
                    mapped,
                    {page["clean_page"] for page in batch},
                    evidence,
                )
            )
        except (
            json.JSONDecodeError,
            TypeError,
            ValueError,
            OSError,
            RuntimeError,
            TimeoutError,
        ) as error:
            raise ValueError(f"Proposed Subsite discovery map failed: {error}") from error

    expected_paths = {page["clean_page"] for page in pages}
    if {path for group in groups for path in group["clean_pages"]} != expected_paths or sum(
        len(group["clean_pages"]) for group in groups
    ) != len(expected_paths):
        raise ValueError("Proposed Subsite discovery map failed: Clean Page accounting changed")

    while len(_mapped_discovery_prompt(groups, max_subsites)) > MAX_PROMPT_CHARACTERS:
        previous_size = len(json.dumps(groups, ensure_ascii=False))
        reduced = []
        for batch in _bounded_batches(
            groups, _reduce_prompt, item_label="mapped Page Summary group"
        ):
            batch_paths = {path for group in batch for path in group["clean_pages"]}
            try:
                response = _extract_json(model(_reduce_prompt(batch)))
                reduced.append(_validated_summary_group(response, batch_paths, evidence))
            except (
                json.JSONDecodeError,
                TypeError,
                ValueError,
                OSError,
                RuntimeError,
                TimeoutError,
            ) as error:
                raise ValueError(f"Proposed Subsite discovery reduction failed: {error}") from error
        if {path for group in reduced for path in group["clean_pages"]} != expected_paths or sum(
            len(group["clean_pages"]) for group in reduced
        ) != len(expected_paths):
            raise ValueError(
                "Proposed Subsite discovery reduction failed: Clean Page accounting changed"
            )
        if (
            len(reduced) >= len(groups)
            and len(json.dumps(reduced, ensure_ascii=False)) >= previous_size
        ):
            raise ValueError(
                "Proposed Subsite discovery could not be reduced within the "
                "20,000-character prompt budget"
            )
        groups = reduced

    prompt = _mapped_discovery_prompt(groups, max_subsites)
    try:
        return _extract_json(model(prompt))
    except (
        json.JSONDecodeError,
        TypeError,
        ValueError,
        OSError,
        RuntimeError,
        TimeoutError,
    ) as error:
        raise ValueError(f"Proposed Subsite discovery failed: {error}") from error


def _validated_concept(raw: Any, pages: dict[str, dict[str, set[str]]]) -> dict[str, Any] | None:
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
    }


def _assignment_prompt(concepts: list[dict[str, Any]], pages: list[dict[str, Any]]) -> str:
    concept_catalog = [
        {
            "id": concept["id"],
            "name": concept["name"][:200],
            "organizing_lens": {
                "kind": concept["organizing_lens"]["kind"],
                "description": concept["organizing_lens"]["description"][:500],
            },
            "purpose": concept["purpose"]["text"][:500],
            "audience": concept["audience"]["text"][:500],
        }
        for concept in concepts
    ]
    catalog = [
        {
            key: page[key]
            for key in ("clean_page", "source_url", "summary", "observations", "issues")
            if key in page
        }
        for page in pages
    ]
    return (
        "Assign every submitted Clean Page to at most one Proposed Subsite in this one "
        "coordinated set. Use only the supplied Page Summary evidence. Return exactly one "
        "assignment record for every submitted clean_page, including pages that should remain "
        "unplaced. Use subsite_id null for unplaced pages; otherwise use one known Subsite ID. "
        "Each record has clean_page, subsite_id, reason (a cited claim), overlap_explanation "
        "(null), and citations. Citations must refer to supported Page Summary fields and their "
        "listed source evidence. Return JSON: "
        '{"assignments":[{"clean_page":"pages/page.md","subsite_id":"id-or-null",'
        '"reason":{"text":"reason","citations":[citation]},'
        '"overlap_explanation":null,"citations":[citation]}]}. '
        f"\n\nProposed Subsites:\n{json.dumps(concept_catalog, ensure_ascii=False)}"
        f"\n\nPage Summary batch:\n{json.dumps(catalog, ensure_ascii=False)}"
    )


def _bounded_batches(
    pages: list[dict[str, Any]],
    prompt: Callable[[list[dict[str, Any]]], str],
    *,
    item_label: str = "Clean Page",
) -> list[list[dict[str, Any]]]:
    batches: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for page in pages:
        candidate = [*current, page]
        if len(prompt(candidate)) <= MAX_PROMPT_CHARACTERS:
            current = candidate
            continue
        if not current:
            raise ValueError(
                f"A single {item_label} cannot fit in the 20,000-character prompt budget; "
                "shorten its Page Summary and try again"
            )
        batches.append(current)
        current = [page]
        if len(prompt(current)) > MAX_PROMPT_CHARACTERS:
            raise ValueError(
                f"A single {item_label} cannot fit in the 20,000-character prompt budget; "
                "shorten its Page Summary and try again"
            )
    if current:
        batches.append(current)
    return batches


def _parse_assignment_batch(
    raw: Any,
    submitted_pages: list[dict[str, Any]],
    concept_ids: set[str],
    evidence: dict[str, dict[str, set[str]]],
) -> list[dict[str, Any]] | None:
    if not isinstance(raw, dict) or not isinstance(raw.get("assignments"), list):
        return None
    expected = {page["clean_page"] for page in submitted_pages}
    assignments: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw["assignments"]:
        if not isinstance(item, dict):
            return None
        clean_page = item.get("clean_page")
        subsite_id = item.get("subsite_id")
        reason = _claim(item.get("reason"), evidence)
        citations = _citation_list(item.get("citations"), evidence)
        overlap = item.get("overlap_explanation")
        if (
            not isinstance(clean_page, str)
            or clean_page not in expected
            or clean_page in seen
            or (
                subsite_id is not None
                and (not isinstance(subsite_id, str) or subsite_id not in concept_ids)
            )
            or reason is None
            or citations is None
            or (overlap is not None and (not isinstance(overlap, str) or not overlap.strip()))
        ):
            return None
        seen.add(clean_page)
        assignments.append(
            {
                "clean_page": clean_page,
                "subsite_id": subsite_id,
                "reason": reason,
                "overlap_explanation": overlap.strip() if isinstance(overlap, str) else None,
                "citations": citations,
            }
        )
    return assignments if seen == expected else None


def _navigation_prompt(concept: dict[str, Any], pages: list[dict[str, Any]]) -> str:
    concept_context = {
        "id": concept["id"],
        "name": concept["name"][:200],
        "organizing_lens": {
            "kind": concept["organizing_lens"]["kind"],
            "description": concept["organizing_lens"]["description"][:500],
        },
        "purpose": concept["purpose"]["text"][:500],
    }
    catalog = [
        {
            key: page[key]
            for key in ("clean_page", "source_url", "summary", "observations", "issues")
            if key in page
        }
        for page in pages
    ]
    return (
        "Create a useful navigation outline for this Proposed Subsite. Cover every submitted "
        "Clean Page exactly once across the navigation sections; do not include other pages. "
        "Use only supported Page Summary evidence in each rationale. Return JSON with shape "
        '{"navigation":[{"label":"section","pages":["pages/page.md"],'
        '"rationale":{"text":"why these pages belong here","citations":[citation]}}]}. '
        "If retrying, correct any invalid or omitted page paths. "
        f"\n\nProposed Subsite:\n{json.dumps(concept_context, ensure_ascii=False)}"
        f"\n\nAssigned Page Summary batch:\n{json.dumps(catalog, ensure_ascii=False)}"
    )


def _parse_navigation(
    raw: Any,
    submitted_pages: list[dict[str, Any]],
    evidence: dict[str, dict[str, set[str]]],
) -> tuple[list[dict[str, Any]], set[str], bool]:
    if not isinstance(raw, dict) or not isinstance(raw.get("navigation"), list):
        return [], set(), False
    expected = {page["clean_page"] for page in submitted_pages}
    navigation: list[dict[str, Any]] = []
    covered: set[str] = set()
    valid = True
    for section in raw["navigation"]:
        if not isinstance(section, dict):
            valid = False
            continue
        label = section.get("label")
        destinations = section.get("pages")
        rationale = _claim(section.get("rationale"), evidence)
        if (
            not isinstance(label, str)
            or not label.strip()
            or not isinstance(destinations, list)
            or not destinations
            or any(
                not isinstance(destination, str)
                or destination not in expected
                or destination in covered
                for destination in destinations
            )
            or rationale is None
        ):
            valid = False
            continue
        normalized_destinations = list(dict.fromkeys(destinations))
        covered.update(normalized_destinations)
        navigation.append(
            {
                "label": label.strip(),
                "pages": normalized_destinations,
                "rationale": rationale,
            }
        )
    complete = valid and covered == expected
    return navigation, covered, complete


def _fallback_navigation(
    clean_page: str, page: dict[str, Any], evidence: dict[str, dict[str, set[str]]]
) -> dict[str, Any]:
    claims = evidence.get(clean_page, {})
    preferred_fields = (
        "summary",
        "observations.topic",
        "observations.page_type",
        "observations.audience",
        *sorted(name for name in claims if name.startswith("observations.")),
    )
    field = next((name for name in preferred_fields if claims.get(name)), None)
    if field is None:
        raise ValueError(
            f"Navigation could not be generated for {clean_page}: no cited Page Summary evidence "
            "is available for the deterministic fallback"
        )
    source_evidence = min(claims[field])
    citation = {
        "clean_page": clean_page,
        "page_summary_fields": [field],
        "source_evidence": [source_evidence],
    }
    summary = page.get("observations", {}).get("topic")
    label = (
        summary.get("value")
        if isinstance(summary, dict) and isinstance(summary.get("value"), str)
        else Path(clean_page).stem.replace("-", " ").replace("_", " ").title()
    )
    return {
        "label": label or Path(clean_page).stem,
        "pages": [clean_page],
        "rationale": {
            "text": "This page is included based on its cited Page Summary evidence.",
            "citations": [citation],
        },
    }


def generate_site_proposals(
    snapshot_path: str | Path,
    model: Callable[[str], str],
    *,
    provider: str,
    max_subsites: int = 6,
) -> Path:
    """Generate one evidence-checked coordinated set of Proposed Subsites."""
    if not isinstance(max_subsites, int) or isinstance(max_subsites, bool) or max_subsites <= 0:
        raise ValueError("max_subsites must be a positive integer")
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
    discovery_prompt = _prompt(summary_pages, max_subsites)
    issues: list[str] = []
    if len(discovery_prompt) > MAX_PROMPT_CHARACTERS:
        discovery = _discover_from_oversized_catalog(
            summary_pages,
            max_subsites,
            model,
            source_evidence,
        )
    else:
        try:
            discovery = _extract_json(model(discovery_prompt))
        except (
            json.JSONDecodeError,
            TypeError,
            ValueError,
            OSError,
            RuntimeError,
            TimeoutError,
        ) as error:
            raise ValueError(f"Proposed Subsite discovery failed: {error}") from error
    raw_concepts = discovery.get("subsites")
    if not isinstance(raw_concepts, list):
        raise TypeError("Proposed Subsite discovery failed: response has no subsites list")

    concepts: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for raw in raw_concepts[:max_subsites]:
        concept = _validated_concept(raw, source_evidence)
        if concept is None or concept["id"] in seen_ids:
            raise ValueError(
                "Proposed Subsite discovery failed: a concept was incomplete, duplicated, "
                "or had unsupported citations"
            )
        seen_ids.add(concept["id"])
        concepts.append(concept)
    if len(raw_concepts) > max_subsites:
        issues.append(
            f"Proposed Subsites beyond the configured ceiling of {max_subsites} were ignored"
        )

    pages_by_path = {page["clean_page"]: page for page in summary_pages}
    assignments: list[dict[str, Any]] = []
    if concepts:
        assignment_prompt = lambda batch: _assignment_prompt(concepts, batch)
        assignment_batches = _bounded_batches(summary_pages, assignment_prompt)
        for batch in assignment_batches:
            prompt = assignment_prompt(batch)
            validated: list[dict[str, Any]] | None = None
            for attempt in range(3):
                try:
                    response = _extract_json(model(prompt))
                    validated = _parse_assignment_batch(
                        response,
                        batch,
                        seen_ids,
                        source_evidence,
                    )
                except (
                    json.JSONDecodeError,
                    TypeError,
                    ValueError,
                    OSError,
                    RuntimeError,
                    TimeoutError,
                ):
                    validated = None
                if validated is not None:
                    break
                if attempt < 2:
                    issues.append("an invalid page assignment batch was retried")
            if validated is None:
                issues.append(
                    "page assignment batch failed validation after two retries; its pages "
                    "were left unplaced"
                )
                assignments.extend(
                    {
                        "clean_page": page["clean_page"],
                        "subsite_id": None,
                        "reason": {
                            "text": (
                                "Page assignment could not be validated after two retries; "
                                "left explicitly unplaced."
                            ),
                            "citations": [],
                        },
                        "overlap_explanation": None,
                        "citations": [],
                    }
                    for page in batch
                )
            else:
                assignments.extend(validated)
    else:
        assignments = [
            {
                "clean_page": page["clean_page"],
                "subsite_id": None,
                "reason": {
                    "text": "No Proposed Subsite was supported by the discovery step.",
                    "citations": [],
                },
                "overlap_explanation": None,
                "citations": [],
            }
            for page in summary_pages
        ]

    proposals = []
    for concept in concepts:
        proposal = {**concept, "pages": [], "navigation": []}
        assigned = [
            assignment for assignment in assignments if assignment["subsite_id"] == concept["id"]
        ]
        proposal["pages"] = [
            {
                "clean_page": assignment["clean_page"],
                "reason": assignment["reason"]["text"],
                "overlap_explanation": assignment["overlap_explanation"],
                "citations": assignment["citations"],
            }
            for assignment in assigned
        ]

        navigation_pages = [pages_by_path[item["clean_page"]] for item in assigned]
        if navigation_pages:
            navigation_prompt = lambda batch, current=concept: _navigation_prompt(current, batch)
            navigation_batches = _bounded_batches(navigation_pages, navigation_prompt)
            for batch in navigation_batches:
                prompt = navigation_prompt(batch)
                parsed_navigation: list[dict[str, Any]] = []
                covered: set[str] = set()
                complete = False
                for attempt in range(2):
                    try:
                        raw_navigation = _extract_json(model(prompt))
                        parsed_navigation, covered, complete = _parse_navigation(
                            raw_navigation,
                            batch,
                            source_evidence,
                        )
                    except (
                        json.JSONDecodeError,
                        TypeError,
                        ValueError,
                        OSError,
                        RuntimeError,
                        TimeoutError,
                    ):
                        parsed_navigation, covered, complete = [], set(), False
                    if complete:
                        break
                    if attempt == 0:
                        issues.append("an invalid or incomplete navigation batch was retried")
                if not complete:
                    issues.append(
                        f"deterministic navigation fallback was used for Subsite {concept['id']}"
                    )
                    parsed_navigation.extend(
                        _fallback_navigation(page["clean_page"], page, source_evidence)
                        for page in batch
                        if page["clean_page"] not in covered
                    )
                proposal["navigation"].extend(parsed_navigation)
        if proposal["pages"]:
            proposals.append(proposal)

    assigned_paths = {
        assignment["clean_page"]
        for assignment in assignments
        if assignment["subsite_id"] is not None
    }
    unplaced = [
        {
            "clean_page": assignment["clean_page"],
            "reason": assignment["reason"],
        }
        for assignment in assignments
        if assignment["subsite_id"] is None
    ]
    for page in summary_pages:
        clean_page = page["clean_page"]
        if clean_page not in assigned_paths and all(
            entry["clean_page"] != clean_page for entry in unplaced
        ):
            unplaced.append(
                {
                    "clean_page": clean_page,
                    "reason": {
                        "text": "No source-supported Subsite assignment was generated.",
                        "citations": [],
                    },
                }
            )

    artifact_data = {
        "schema_version": 1,
        "provenance": provenance(snapshot, ["page-summaries.json"]),
        "processing": {"provider": provider, "notice": PROCESSING_NOTICE},
        "source_page_summaries": "page-summaries.json",
        "proposals": proposals,
        "unplaced_pages": unplaced,
        "issues": issues,
    }
    artifact_text = json.dumps(artifact_data, indent=2, ensure_ascii=False) + "\n"
    destination = snapshot / "site-proposals.json"
    archive_revision(snapshot, destination, "site-proposals")
    destination.write_text(artifact_text, encoding="utf-8")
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


def require_approved_site_proposal(snapshot_path: str | Path, proposal_id: str) -> dict[str, Any]:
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
