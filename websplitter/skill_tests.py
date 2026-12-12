import hashlib
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .content_skills import _proposal_sources, _skill_name
from .json_response import parse_json_object
from .proposals import MAX_PROMPT_CHARACTERS, require_approved_site_proposal
from .provenance import archive_revision, artifact_is_current

_CATEGORIES = {"scope", "terminology", "source_grounding", "unknowns"}
_MAX_PROMPT_CHARACTERS = MAX_PROMPT_CHARACTERS
_MODEL_FIXED_CONTEXT_RESERVE = 100
_SUGGESTION_PROMPT_BUDGET = 16_000
_MAX_SELECTED_PAGES = 5


def _words(text: str) -> set[str]:
    return {word.casefold() for word in re.findall(r"\w+", text) if len(word) > 1}


def _source_index(sources: list[dict[str, Any]]) -> list[dict[str, str]]:
    index = []
    for source in sources:
        page = source["clean_page"]
        title = next(
            (
                item["text"].lstrip("#").strip()
                for item in source["evidence"]
                if item.get("source") == "Clean Page"
                and isinstance(item.get("text"), str)
                and item["text"].startswith("#")
            ),
            Path(page).stem.replace("-", " ").replace("_", " "),
        )
        summary = source.get("page_summary", {})
        summary_text = summary.get("text", "") if isinstance(summary, dict) else ""
        index.append(
            {
                "clean_page": page,
                "title": title[:160],
                "summary": summary_text[:400] if isinstance(summary_text, str) else "",
            }
        )
    return index


def _selection_prompt(
    skill: str,
    task: str,
    source_index: list[dict[str, str]],
    previous_result: str | None = None,
) -> str:
    correction = (
        f"\n\nThe previous selection was invalid: {previous_result[:500]}. "
        "Return only valid member Clean Page paths."
        if previous_result is not None
        else ""
    )
    return (
        "Select no more than five member Clean Pages that are most relevant to the task. "
        "Use the Content Skill and compact source index only; do not use or request expected "
        "points. Return JSON only with shape "
        '{"clean_pages":["pages/page.md"]}.\n\n'
        f"Content Skill:\n{skill}\n\n"
        f"Compact source index:\n{json.dumps(source_index, ensure_ascii=False)}\n\n"
        f"Developer task:\n{task}{correction}"
    )


def _fallback_selection(task: str, source_index: list[dict[str, str]]) -> list[str]:
    task_words = _words(task)
    ranked = sorted(
        enumerate(source_index),
        key=lambda item: (
            -len(task_words & _words(f"{item[1]['title']} {item[1]['summary']}")),
            item[0],
        ),
    )
    return [item["clean_page"] for _, item in ranked[:_MAX_SELECTED_PAGES]]


def _select_sources(
    skill: str,
    task: str,
    sources: list[dict[str, Any]],
    model: Callable[[str], str],
) -> list[dict[str, Any]]:
    source_index = _source_index(sources)
    member_paths = {source["clean_page"] for source in sources}
    previous_result: str | None = None
    for _ in range(2):
        prompt = _selection_prompt(skill, task, source_index, previous_result)
        if len(prompt) > MAX_PROMPT_CHARACTERS:
            raise ValueError("source-selection prompt exceeds the 20,000-character limit")
        try:
            raw_response = model(prompt)
            response = _model_object(raw_response, "source selection")
            selected = response.get("clean_pages")
            if (
                isinstance(selected, list)
                and 0 < len(selected) <= _MAX_SELECTED_PAGES
                and all(isinstance(path, str) and path in member_paths for path in selected)
                and len(selected) == len(set(selected))
            ):
                return [source for source in sources if source["clean_page"] in selected]
            previous_result = json.dumps(selected, ensure_ascii=False)
        except (TypeError, ValueError, RuntimeError, OSError, TimeoutError) as error:
            previous_result = str(error)
    fallback_paths = set(_fallback_selection(task, source_index))
    return [source for source in sources if source["clean_page"] in fallback_paths]


def _answer_evidence(task: str, selected_sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    task_words = _words(task)
    selected = []
    for source in selected_sources:
        evidence = [
            item
            for item in source["evidence"]
            if item.get("source") == "Clean Page" and isinstance(item.get("text"), str)
        ]
        relevant = [item for item in evidence if task_words & _words(item["text"])]
        selected.append(
            {
                "clean_page": source["clean_page"],
                "evidence": relevant or evidence,
            }
        )
    return selected


def _judge_evidence(
    case: dict[str, Any],
    answer: dict[str, Any],
    sources: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    relevant_ids = {
        evidence_id
        for expected in case["expected_points"]
        for evidence_id in expected["evidence_ids"]
    }
    citations = answer.get("evidence_ids")
    if isinstance(citations, list):
        relevant_ids.update(item for item in citations if isinstance(item, str))
    evidence_by_page = {
        source["clean_page"]: [
            item
            for item in source["evidence"]
            if item.get("source") == "Clean Page" and item.get("id") in relevant_ids
        ]
        for source in sources
    }
    referenced_pages = {expected["clean_page"] for expected in case["expected_points"]}
    if isinstance(citations, list):
        referenced_pages.update(
            source["clean_page"]
            for source in sources
            if any(
                item.get("id") in citations
                for item in source["evidence"]
                if item.get("source") == "Clean Page"
            )
        )
    return [
        {"clean_page": page, "evidence": evidence_by_page[page]}
        for page in sorted(referenced_pages)
        if page in evidence_by_page
    ]


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _extract_cases(response: str) -> list[dict[str, Any]]:
    result = parse_json_object(response)
    if not isinstance(result.get("cases"), list):
        raise TypeError("model returned an invalid Skill Test set")
    return result["cases"]


def _validate_cases(
    raw_cases: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    *,
    require_all_categories: bool = True,
) -> list[dict[str, Any]]:
    evidence_by_page = {
        source["clean_page"]: {
            item["id"] for item in source["evidence"] if isinstance(item.get("id"), str)
        }
        for source in sources
    }
    cases = []
    seen_ids: set[str] = set()
    categories: set[str] = set()
    for raw in raw_cases:
        if not isinstance(raw, dict):
            raise TypeError("model returned an invalid Skill Test case")
        case_id = raw.get("id")
        category = raw.get("category")
        task = raw.get("task")
        expected_points = raw.get("expected_points")
        if (
            not isinstance(case_id, str)
            or not case_id.strip()
            or case_id in seen_ids
            or category not in _CATEGORIES
            or not isinstance(task, str)
            or not task.strip()
            or not isinstance(expected_points, list)
            or not expected_points
        ):
            raise ValueError("model returned an incomplete or duplicate Skill Test case")
        points = []
        for expected in expected_points:
            if not isinstance(expected, dict):
                raise TypeError("Skill Test expected points must be source-backed objects")
            point = expected.get("point")
            clean_page = expected.get("clean_page")
            evidence_ids = expected.get("evidence_ids")
            valid_evidence = evidence_by_page.get(clean_page, set())
            if (
                not isinstance(point, str)
                or not point.strip()
                or not isinstance(clean_page, str)
                or not isinstance(evidence_ids, list)
                or not evidence_ids
                or any(not isinstance(item, str) or item not in valid_evidence for item in evidence_ids)
            ):
                raise ValueError("Skill Test expected point cites unavailable source evidence")
            points.append(
                {
                    "point": point.strip(),
                    "clean_page": clean_page,
                    "evidence_ids": list(dict.fromkeys(evidence_ids)),
                }
            )
        cases.append(
            {
                "id": case_id.strip(),
                "category": category,
                "task": task.strip(),
                "expected_points": points,
            }
        )
        seen_ids.add(case_id)
        categories.add(category)
    if require_all_categories and categories != _CATEGORIES:
        missing = ", ".join(sorted(_CATEGORIES - categories))
        raise ValueError(f"Skill Test set must cover every behavior category; missing: {missing}")
    return cases


def _claim_text(value: Any, limit: int = 500) -> str:
    text = value.get("text") if isinstance(value, dict) else value
    return text[:limit] if isinstance(text, str) else ""


def _proposal_index(proposal: dict[str, Any]) -> dict[str, Any]:
    lens = proposal.get("organizing_lens")
    navigation = proposal.get("navigation")
    return {
        "id": str(proposal.get("id", ""))[:100],
        "name": str(proposal.get("name", ""))[:200],
        "organizing_lens": {
            "kind": lens.get("kind", "")[:100],
            "description": str(lens.get("description", ""))[:500],
        }
        if isinstance(lens, dict)
        else {},
        "purpose": _claim_text(proposal.get("purpose")),
        "audience": _claim_text(proposal.get("audience")),
        "navigation_sections": [
            section["label"][:100]
            for section in navigation[:100]
            if isinstance(section, dict) and isinstance(section.get("label"), str)
        ]
        if isinstance(navigation, list)
        else [],
    }


def _sample_evidence(source: dict[str, Any]) -> list[dict[str, Any]]:
    lines = [
        item
        for item in source.get("evidence", [])
        if isinstance(item, dict)
        and item.get("source") == "Clean Page"
        and isinstance(item.get("id"), str)
        and isinstance(item.get("text"), str)
    ]
    if not lines:
        return []
    sample_count = min(8, len(lines))
    if sample_count == 1:
        selected = [lines[0]]
    else:
        indexes = {
            round(index * (len(lines) - 1) / (sample_count - 1))
            for index in range(sample_count)
        }
        selected = [lines[index] for index in sorted(indexes)]
    return [{"id": item["id"], "text": item["text"][:240]} for item in selected]


def _suggestion_prompt(
    proposal: dict[str, Any], section_label: str, sources: list[dict[str, Any]]
) -> str:
    source_index = [
        {
            "clean_page": source["clean_page"],
            "evidence": _sample_evidence(source),
        }
        for source in sources
    ]
    return (
        "Propose candidate Skill Test cases for this Content Skill using only the approved "
        "Proposed Subsite and sampled source evidence. Cover this navigation section while "
        "keeping cases useful for the whole subsite. Include cases in any applicable categories "
        "from scope, terminology, source_grounding, and unknowns; the merged test set must cover "
        "all four. Tests should ask a "
        "realistic question or task. Each expected point must be a specific source-backed "
        "claim and cite a Clean Page and evidence IDs supplied below. For an unknowns test, "
        "ask about information the sources do not establish and expect the Content Skill to "
        "say it is unknown rather than guess. Return JSON only with shape "
        '{"cases":[{"id":"stable-id","category":"scope|terminology|source_grounding|unknowns",'
        '"task":"question or task","expected_points":[{"point":"expected behavior or fact",'
        '"clean_page":"pages/page.md","evidence_ids":["page:..."]}]}]}. Do not invent evidence '
        "IDs. These are editable suggestions for developer review, not authoritative tests.\n\n"
        f"Approved Proposed Subsite:\n"
        f"{json.dumps(_proposal_index(proposal), ensure_ascii=False)}\n\n"
        f"Navigation section: {section_label[:200]}\n"
        f"Compact source index and sampled line evidence:\n"
        f"{json.dumps(source_index, ensure_ascii=False)}"
    )


def _navigation_batches(
    proposal: dict[str, Any], sources: list[dict[str, Any]]
) -> list[tuple[str, list[dict[str, Any]], str]]:
    source_by_page = {source["clean_page"]: source for source in sources}
    sections = proposal.get("navigation")
    section_pages: list[tuple[str, list[dict[str, Any]]]] = []
    assigned: set[str] = set()
    if isinstance(sections, list):
        for section in sections:
            if not isinstance(section, dict) or not isinstance(section.get("pages"), list):
                continue
            label = section.get("label")
            label = label.strip() if isinstance(label, str) and label.strip() else "Navigation"
            pages = []
            for page in section["pages"]:
                if isinstance(page, str) and page in source_by_page and page not in assigned:
                    pages.append(source_by_page[page])
                    assigned.add(page)
            if pages:
                section_pages.append((label, pages))
    unplaced = [source for source in sources if source["clean_page"] not in assigned]
    if unplaced:
        section_pages.append(("Other Proposed Subsite pages", unplaced))

    batches: list[tuple[str, list[dict[str, Any]], str]] = []
    for label, pages in section_pages:
        current: list[dict[str, Any]] = []
        for page in pages:
            candidate = [*current, page]
            prompt = _suggestion_prompt(proposal, label, candidate)
            if len(prompt) <= _SUGGESTION_PROMPT_BUDGET:
                current = candidate
                continue
            if current:
                batches.append((label, current, _suggestion_prompt(proposal, label, current)))
            current = [page]
            prompt = _suggestion_prompt(proposal, label, current)
            if len(prompt) > _SUGGESTION_PROMPT_BUDGET:
                raise ValueError(
                    "A sampled Clean Page cannot fit in the Skill Test suggestion prompt budget"
                )
        if current:
            batches.append((label, current, _suggestion_prompt(proposal, label, current)))
    if any(len(prompt) > _SUGGESTION_PROMPT_BUDGET for _, _, prompt in batches):
        raise ValueError("Skill Test suggestion prompt exceeds its character budget")
    return batches


def _corrected_prompt(prompt: str, response: str, error: Exception) -> str:
    correction = (
        "\n\nCorrection: the previous suggestion response was invalid "
        f"({str(error)[:300]}). Return a corrected JSON object in the requested shape only. "
        "Use only the supplied evidence IDs.\nPrevious response excerpt:\n"
    )
    prompt_limit = _MAX_PROMPT_CHARACTERS - _MODEL_FIXED_CONTEXT_RESERVE
    available = prompt_limit - len(prompt) - len(correction)
    excerpt = response[: max(0, min(3_500, available))]
    result = prompt + correction + excerpt
    if len(result) > prompt_limit:
        raise ValueError("Skill Test correction prompt exceeds its character budget")
    return result


def _propose_batch(
    prompt: str,
    batch_sources: list[dict[str, Any]],
    model: Callable[[str], str],
) -> list[dict[str, Any]]:
    current_prompt = prompt
    last_error: Exception = ValueError("empty candidate set")
    for attempt in range(3):
        response = model(current_prompt)
        try:
            raw_cases = _extract_cases(response)
            if not raw_cases:
                raise ValueError("model returned an empty candidate set")
            return _validate_cases(raw_cases, batch_sources, require_all_categories=False)
        except (json.JSONDecodeError, TypeError, ValueError) as error:
            last_error = error
            if attempt < 2:
                response_text = response if isinstance(response, str) else repr(response)
                current_prompt = _corrected_prompt(prompt, response_text, error)
    raise ValueError(f"Skill Test suggestions failed after two retries: {last_error}")


def propose_skill_tests(
    snapshot_path: str | Path, proposal_id: str, model: Callable[[str], str]
) -> Path:
    """Create editable, source-grounded Skill Test suggestions for a generated Content Skill."""
    snapshot = Path(snapshot_path)
    proposal = require_approved_site_proposal(snapshot, proposal_id)
    sources, _ = _proposal_sources(snapshot, proposal)
    skill_dir = snapshot / ".opencode" / "skills" / _skill_name(proposal_id)
    skill_path = skill_dir / "SKILL.md"
    if not skill_path.is_file():
        raise ValueError("generate the Content Skill before proposing Skill Tests")
    proposed_cases = []
    seen_ids: set[str] = set()
    for batch_number, (_, batch_sources, prompt) in enumerate(
        _navigation_batches(proposal, sources), start=1
    ):
        candidates = _propose_batch(prompt, batch_sources, model)
        for case in candidates:
            case_id = case["id"]
            if case_id in seen_ids:
                case_id = f"section-{batch_number}-{case_id}"
                suffix = 2
                while case_id in seen_ids:
                    case_id = f"section-{batch_number}-{suffix}-{case['id']}"
                    suffix += 1
                case["id"] = case_id
            seen_ids.add(case_id)
            proposed_cases.append(case)
    cases = _validate_cases(proposed_cases, sources)
    artifact = skill_dir / "tests.json"
    archive_revision(snapshot, artifact, f"skills/{_skill_name(proposal_id)}-tests")
    artifact.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "proposal_id": proposal_id,
                "cases": cases,
                "execution": None,
                "approval": {"status": "unapproved"},
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    return artifact


def _model_object(response: str, description: str) -> dict[str, Any]:
    if not isinstance(response, str):
        raise TypeError(f"model response for {description} must be text")
    try:
        return parse_json_object(response)
    except TypeError as error:
        raise TypeError(f"model returned an invalid {description}") from error


def _answer_prompt(skill: str, task: str, evidence: list[dict[str, Any]]) -> str:
    return (
        "Act as an agent following this Content Skill. Answer the developer's task using only "
        "the provided source evidence. Do not invent facts; explicitly identify unknowns. Keep "
        "within the skill's scope and use its terminology. Return JSON only with shape "
        '{"answer":"your answer","evidence_ids":["page:..."]}.\n\n'
        f"Content Skill:\n{skill}\n\n"
        f"Bounded Clean Page evidence:\n{json.dumps(evidence, ensure_ascii=False)}\n\n"
        f"Developer task:\n{task}"
    )


def _judge_prompt(
    case: dict[str, Any],
    answer: dict[str, Any],
    evidence: list[dict[str, Any]],
) -> str:
    return (
        "Evaluate the tested Content Skill response against this Skill Test. Check whether it "
        "follows scope and exclusions, uses the relevant terminology, grounds factual claims in "
        "the supplied source evidence and cites it, and says when information is unknown instead "
        "of guessing. The test category identifies the primary behavior to scrutinize. Do not "
        "require exact prose; judge the expected points and source-backed behavior. Return JSON "
        'only with shape {"passed":true,"findings":["specific reason if failed"]}.\n\n'
        f"Skill Test:\n{json.dumps(case, ensure_ascii=False)}\n\n"
        f"Candidate response:\n{json.dumps(answer, ensure_ascii=False)}\n\n"
        f"Relevant Clean Page evidence:\n{json.dumps(evidence, ensure_ascii=False)}"
    )


def run_skill_tests(
    snapshot_path: str | Path,
    proposal_id: str,
    model: Callable[[str], str],
    *,
    case_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Run the reviewed Skill Test artifact and save behavior-oriented results."""
    snapshot = Path(snapshot_path)
    proposal = require_approved_site_proposal(snapshot, proposal_id)
    sources, _ = _proposal_sources(snapshot, proposal)
    skill_dir = snapshot / ".opencode" / "skills" / _skill_name(proposal_id)
    skill_path = skill_dir / "SKILL.md"
    artifact = skill_dir / "tests.json"
    if not skill_path.is_file() or not artifact.is_file():
        raise ValueError("generate the Content Skill and its Skill Tests before running tests")
    data = json.loads(artifact.read_text(encoding="utf-8"))
    if (
        not isinstance(data, dict)
        or data.get("proposal_id") != proposal_id
        or not isinstance(data.get("cases"), list)
    ):
        raise ValueError("Skill Test artifact has an invalid structure")
    all_cases = _validate_cases(data["cases"], sources)
    cases = all_cases
    if case_ids is not None:
        known_ids = {case["id"] for case in cases}
        unknown_ids = set(case_ids) - known_ids
        if unknown_ids:
            raise ValueError(f"unknown Skill Test case ID(s): {', '.join(sorted(unknown_ids))}")
        selected_ids = set(case_ids)
        cases = [case for case in cases if case["id"] in selected_ids]
    scope = "full" if case_ids is None or len(cases) == len(all_cases) else "partial"
    skill = skill_path.read_text(encoding="utf-8")
    known_evidence = {
        item["id"]
        for source in sources
        for item in source["evidence"]
        if isinstance(item.get("id"), str)
    }
    results = []
    for case in cases:
        findings: list[str] = []
        try:
            selected_sources = _select_sources(skill, case["task"], sources, model)
        except (TypeError, ValueError, RuntimeError, OSError, TimeoutError) as error:
            selected_sources = []
            findings.append(f"Clean Page selection failed: {error}")
        answer_evidence = _answer_evidence(case["task"], selected_sources)
        if selected_sources:
            answer_prompt = _answer_prompt(skill, case["task"], answer_evidence)
            try:
                if len(answer_prompt) > MAX_PROMPT_CHARACTERS:
                    raise ValueError(
                        "required answer evidence exceeds the 20,000-character prompt limit"
                    )
                answer = _model_object(model(answer_prompt), "skill response")
            except (TypeError, ValueError, RuntimeError, OSError, TimeoutError) as error:
                answer = {}
                findings.append(f"Content Skill response could not be evaluated: {error}")
        else:
            answer = {}
        response_text = answer.get("answer")
        citations = answer.get("evidence_ids")
        if (
            not isinstance(response_text, str)
            or not response_text.strip()
            or not isinstance(citations, list)
            or any(not isinstance(item, str) or item not in known_evidence for item in citations)
        ):
            findings.append("response is missing an answer or cites unavailable source evidence")
        response_citations = citations if isinstance(citations, list) else []
        expected_evidence = {
            evidence_id
            for expected in case["expected_points"]
            for evidence_id in expected["evidence_ids"]
        }
        if case["category"] != "unknowns" and not expected_evidence.intersection(
            item for item in response_citations if isinstance(item, str)
        ):
            findings.append("response does not cite evidence supporting the expected points")
        if isinstance(response_text, str) and response_text.strip():
            try:
                judge_evidence = _judge_evidence(case, answer, sources)
                judge_prompt = _judge_prompt(case, answer, judge_evidence)
                if len(judge_prompt) > MAX_PROMPT_CHARACTERS:
                    raise ValueError(
                        "relevant judge evidence exceeds the 20,000-character prompt limit"
                    )
                judgment = _model_object(model(judge_prompt), "test judgment")
            except (TypeError, ValueError, RuntimeError, OSError, TimeoutError) as error:
                findings.append(f"Skill Test evaluator failed: {error}")
            else:
                passed = judgment.get("passed")
                judge_findings = judgment.get("findings")
                if not isinstance(passed, bool) or not isinstance(judge_findings, list):
                    findings.append("evaluator returned an invalid Skill Test judgment")
                else:
                    findings.extend(
                        item for item in judge_findings if isinstance(item, str) and item.strip()
                    )
                    if not passed and not findings:
                        findings.append("evaluator marked the response as failing")
        status = "passed" if not findings else "failed"
        results.append(
            {
                "id": case["id"],
                "category": case["category"],
                "task": case["task"],
                "status": status,
                "answer": response_text if isinstance(response_text, str) else "",
                "evidence_ids": citations if isinstance(citations, list) else [],
                "findings": findings,
            }
        )
    passed_count = sum(result["status"] == "passed" for result in results)
    execution = {
        "status": "passed" if passed_count == len(results) else "failed",
        "scope": scope,
        "passed": passed_count,
        "failed": len(results) - passed_count,
        "cases": results,
        "run_at": datetime.now(UTC).isoformat(),
        "case_set_sha256": _fingerprint(all_cases),
        "skill_sha256": hashlib.sha256(skill_path.read_bytes()).hexdigest(),
        "sources_sha256": _fingerprint(sources),
    }
    data["cases"] = all_cases
    data["execution"] = execution
    data["approval"] = {"status": "unapproved"}
    archive_revision(snapshot, artifact, f"skills/{_skill_name(proposal_id)}-tests")
    artifact.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return execution


def approve_content_skill(
    snapshot_path: str | Path,
    proposal_id: str,
    *,
    accept_failures: bool = False,
    limitations: str | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Approve a tested Content Skill, requiring an explicit record for accepted failures."""
    snapshot = Path(snapshot_path)
    proposal = require_approved_site_proposal(snapshot, proposal_id)
    skill_dir = snapshot / ".opencode" / "skills" / _skill_name(proposal_id)
    artifact = skill_dir / "tests.json"
    skill_path = skill_dir / "SKILL.md"
    provenance_path = skill_dir / "provenance.json"
    if provenance_path.is_file():
        skill_provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
        if not isinstance(skill_provenance, dict) or not artifact_is_current(
            snapshot, {"provenance": skill_provenance}
        ):
            raise ValueError("Content Skill is stale; regenerate it before approval")
    if not artifact.is_file():
        raise ValueError("Content Skill has no Skill Test report; run its Skill Tests first")
    data = json.loads(artifact.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("proposal_id") != proposal_id:
        raise ValueError("Skill Test artifact has an invalid structure")
    execution = data.get("execution")
    if (
        not isinstance(execution, dict)
        or execution.get("status") not in {"passed", "failed"}
        or not isinstance(execution.get("cases"), list)
        or not execution["cases"]
    ):
        raise ValueError("Content Skill must have a completed Skill Test report before approval")
    if execution.get("scope") != "full":
        raise ValueError(
            "Content Skill approval requires an explicit full-scope Skill Test execution; "
            "rerun Skill Tests"
        )
    if not skill_path.is_file():
        raise ValueError("Content Skill is missing; generate it and rerun Skill Tests")
    sources, _ = _proposal_sources(snapshot, proposal)
    if (
        execution.get("case_set_sha256") != _fingerprint(data.get("cases"))
        or execution.get("skill_sha256")
        != hashlib.sha256(skill_path.read_bytes()).hexdigest()
        or execution.get("sources_sha256") != _fingerprint(sources)
    ):
        raise ValueError("Content Skill or Skill Tests changed after execution; rerun Skill Tests")
    current_case_ids = [
        case.get("id") for case in data["cases"] if isinstance(case, dict)
    ]
    executed_case_ids = [
        case.get("id") for case in execution["cases"] if isinstance(case, dict)
    ]
    if (
        len(current_case_ids) != len(data["cases"])
        or len(executed_case_ids) != len(execution["cases"])
        or any(not isinstance(case_id, str) for case_id in current_case_ids + executed_case_ids)
        or len(executed_case_ids) != len(current_case_ids)
        or set(executed_case_ids) != set(current_case_ids)
    ):
        raise ValueError(
            "Full-scope Skill Test report does not cover every current case; rerun Skill Tests"
        )
    case_statuses = [
        case.get("status") if isinstance(case, dict) else None for case in execution["cases"]
    ]
    failed_cases = sum(status == "failed" for status in case_statuses)
    passed_cases = sum(status == "passed" for status in case_statuses)
    if (
        failed_cases != execution.get("failed")
        or passed_cases != execution.get("passed")
        or failed_cases + passed_cases != len(case_statuses)
    ):
        raise ValueError("Skill Test report has inconsistent case results")
    normalized_limitations = limitations.strip() if isinstance(limitations, str) else ""
    if failed_cases and (not accept_failures or not normalized_limitations):
        raise ValueError(
            "failing Content Skill is not approvable; explicitly accept failures and record "
            "known limitations"
        )
    if bool(failed_cases) != (execution["status"] == "failed"):
        raise ValueError("Skill Test report status does not match its case results")

    approval: dict[str, Any] = {
        "status": "approved_with_accepted_failures" if failed_cases else "approved"
    }
    if failed_cases:
        approval["failure_acceptance"] = {
            "accepted": True,
            "limitations": normalized_limitations,
        }
    data["approval"] = approval
    archive_revision(snapshot, artifact, f"skills/{_skill_name(proposal_id)}-tests")
    artifact.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return artifact, approval


def read_content_skill_tests(snapshot_path: str | Path, proposal_id: str) -> dict[str, Any]:
    """Read the Skill Test cases, report, and approval state for developer review."""
    artifact = (
        Path(snapshot_path)
        / ".opencode"
        / "skills"
        / _skill_name(proposal_id)
        / "tests.json"
    )
    if not artifact.is_file():
        raise ValueError("Content Skill has no Skill Test artifact")
    data = json.loads(artifact.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("proposal_id") != proposal_id:
        raise ValueError("Skill Test artifact has an invalid structure")
    execution = data.get("execution")
    skill_path = artifact.parent / "SKILL.md"
    provenance_path = artifact.parent / "provenance.json"
    data["skill_status"] = "current"
    if provenance_path.is_file():
        try:
            skill_provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
            if not isinstance(skill_provenance, dict) or not artifact_is_current(
                Path(snapshot_path), {"provenance": skill_provenance}
            ):
                data["skill_status"] = "stale"
        except (OSError, ValueError):
            data["skill_status"] = "stale"
    try:
        proposal = require_approved_site_proposal(snapshot_path, proposal_id)
        sources, _ = _proposal_sources(Path(snapshot_path), proposal)
        data["execution_current"] = (
            isinstance(execution, dict)
            and skill_path.is_file()
            and execution.get("case_set_sha256") == _fingerprint(data.get("cases"))
            and execution.get("skill_sha256")
            == hashlib.sha256(skill_path.read_bytes()).hexdigest()
            and execution.get("sources_sha256") == _fingerprint(sources)
        )
    except (OSError, TypeError, ValueError):
        data["execution_current"] = False
    return data
