import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .provenance import archive_revision, provenance, source_files

PROCESSING_NOTICE = (
    "Crawled content may be sent to the model provider configured for OpenCode. "
    "Processing is not guaranteed to be local-only."
)
MAX_SUMMARY_CHARACTERS = 320


def _unknown_observations() -> dict[str, Any]:
    return {
        "topic": {"value": None, "evidence": []},
        "audience": {"value": None, "evidence": []},
        "page_type": {"value": None, "evidence": []},
        "tasks": [],
        "named_entities": [],
    }


def _extract_json(response: str) -> dict[str, Any]:
    if not isinstance(response, str):
        raise TypeError("model response must be text")
    candidate = response.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", candidate, re.DOTALL | re.IGNORECASE)
    if fenced:
        candidate = fenced.group(1)
    parsed = json.loads(candidate)
    if not isinstance(parsed, dict):
        raise TypeError("model response must be a JSON object")
    return parsed


def _claim(
    value: Any,
    evidence: Any,
    valid_evidence: set[str],
    issues: list[str],
    label: str,
) -> dict[str, Any]:
    if value is None:
        return {"value": None, "evidence": []}
    if not isinstance(value, str) or not value.strip():
        issues.append(f"{label} was not a usable text claim")
        return {"value": None, "evidence": []}
    if not isinstance(evidence, list) or not evidence:
        issues.append(f"{label} has no supporting evidence")
        return {"value": None, "evidence": []}
    if any(not isinstance(reference, str) or reference not in valid_evidence for reference in evidence):
        issues.append(f"{label} refers to unavailable evidence")
        return {"value": None, "evidence": []}
    return {"value": value.strip(), "evidence": list(dict.fromkeys(evidence))}


def _validate_response(
    response: str, valid_evidence: set[str]
) -> tuple[dict[str, Any], list[str]]:
    issues: list[str] = []
    try:
        model_result = _extract_json(response)
    except (json.JSONDecodeError, TypeError, ValueError):
        return {"text": "", "evidence": []}, ["model response was not valid JSON"]

    raw_summary = model_result.get("summary")
    if not isinstance(raw_summary, dict):
        summary = {"text": "", "evidence": []}
        issues.append("summary is missing")
    else:
        summary_claim = _claim(
            raw_summary.get("text"),
            raw_summary.get("evidence"),
            valid_evidence,
            issues,
            "summary",
        )
        summary_text = summary_claim["value"] or ""
        summary_evidence = summary_claim["evidence"]
        if len(summary_text) > MAX_SUMMARY_CHARACTERS:
            issues.append("summary is longer than the concise summary limit")
            summary_text = ""
            summary_evidence = []
        summary = {
            "text": summary_text,
            "evidence": summary_evidence,
        }

    raw_observations = model_result.get("observations")
    if not isinstance(raw_observations, dict):
        raw_observations = {}
        issues.append("structured observations are missing")

    observations = _unknown_observations()
    for field in ("topic", "audience", "page_type"):
        raw_claim = raw_observations.get(field)
        if not isinstance(raw_claim, dict):
            issues.append(f"{field} observation is missing")
            continue
        observations[field] = _claim(
            raw_claim.get("value"),
            raw_claim.get("evidence"),
            valid_evidence,
            issues,
            field,
        )

    for field in ("tasks", "named_entities"):
        raw_claims = raw_observations.get(field)
        if not isinstance(raw_claims, list):
            issues.append(f"{field} observations are missing or malformed")
            continue
        observations[field] = []
        for index, raw_claim in enumerate(raw_claims):
            if not isinstance(raw_claim, dict):
                issues.append(f"{field}[{index}] is malformed")
                continue
            claim = _claim(
                raw_claim.get("value"),
                raw_claim.get("evidence"),
                valid_evidence,
                issues,
                f"{field}[{index}]",
            )
            if claim["value"] is not None:
                observations[field].append(claim)
    return {"summary": summary, "observations": observations}, issues


def page_evidence_context(
    markdown_path: Path, snapshot: Path, assets: list[dict[str, Any]]
) -> tuple[str, dict[str, Any], set[str]]:
    """Build the current source-evidence records used by evidence-derived stages."""
    markdown = markdown_path.read_text(encoding="utf-8")
    metadata_path = markdown_path.with_name(f"{markdown_path.stem}.metadata.json")
    metadata = (
        json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path.exists() else {}
    )
    source_url = metadata.get("source_url") or ""
    if not isinstance(source_url, str):
        source_url = ""
    evidence = []
    for line_number, text in enumerate(markdown.splitlines(), start=1):
        if text.strip():
            evidence.append(
                {
                    "id": f"page:{source_url}#L{line_number}",
                    "source": "Clean Page",
                    "line": line_number,
                    "text": text,
                }
            )
    for field in ("title", "description", "author", "published", "tags"):
        value = metadata.get(field)
        if value:
            evidence.append(
                {
                    "id": f"metadata:{source_url}#{field}",
                    "source": "Clean Page metadata",
                    "field": field,
                    "value": value,
                }
            )
    for asset in assets:
        if asset.get("source_page_url") == source_url:
            alt = asset.get("alt")
            caption = asset.get("caption")
            if not alt and not caption:
                continue
            asset_id = f"asset:{asset.get('url', '')}"
            evidence.append(
                {
                    "id": asset_id,
                    "source": "Asset metadata",
                    "url": asset.get("url"),
                    "filename": asset.get("filename"),
                    "media_type": asset.get("media_type"),
                    "alt": alt,
                    "caption": caption,
                    "note": "Only recorded Asset metadata is evidence; file contents are not interpreted.",
                }
            )
    context: dict[str, Any] = {
        "clean_page_path": markdown_path.relative_to(snapshot).as_posix(),
        "source_url": source_url,
        "metadata": metadata,
        "evidence": evidence,
    }
    valid_evidence: set[str] = set()
    for item in evidence:
        evidence_id = item.get("id")
        if isinstance(evidence_id, str):
            valid_evidence.add(evidence_id)
    return source_url, context, valid_evidence


def _prompt(context: dict[str, Any]) -> str:
    return (
        "Create an evidence-based Page Summary for this Clean Page. Use only the supplied "
        "Clean Page and Asset metadata; do not infer unsupported facts or use outside knowledge. "
        f"Keep the summary to at most {MAX_SUMMARY_CHARACTERS} characters. "
        "Return a single JSON object with this exact shape: "
        '{"summary":{"text":"short description","evidence":["evidence-id"]},'
        '"observations":{"topic":{"value":"text or null","evidence":["evidence-id"]},'
        '"audience":{"value":"text or null","evidence":["evidence-id"]},'
        '"page_type":{"value":"text or null","evidence":["evidence-id"]},'
        '"tasks":[{"value":"text","evidence":["evidence-id"]}],'
        '"named_entities":[{"value":"text","evidence":["evidence-id"]}]}}. '
        "Use null and an empty evidence list when a scalar observation is unknown; use empty "
        "lists when no tasks or named entities are supported. Cite only supplied evidence IDs "
        "for every claim. Asset metadata may support claims only about its recorded text, "
        "not uninspected file contents.\n\n"
        f"Evidence context:\n{json.dumps(context, ensure_ascii=False)}"
    )


def generate_page_summaries(
    snapshot_path: str | Path,
    model: Callable[[str], str],
    *,
    provider: str,
) -> Path:
    """Generate evidence-checked summaries for every Clean Page in a Crawl Snapshot."""
    snapshot = Path(snapshot_path)
    pages_root = snapshot / "pages"
    if not (snapshot / "snapshot.json").is_file() or not pages_root.is_dir():
        raise ValueError("path does not contain a Crawl Snapshot")

    assets_path = snapshot / "assets.json"
    assets = json.loads(assets_path.read_text(encoding="utf-8")) if assets_path.exists() else []
    pages = []
    for markdown_path in sorted(pages_root.rglob("*.md")):
        source_url, context, valid_evidence = page_evidence_context(
            markdown_path, snapshot, assets
        )
        issues: list[str] = []
        try:
            generated = model(_prompt(context))
            summary, issues = _validate_response(generated, valid_evidence)
        except (OSError, RuntimeError, TimeoutError, ValueError) as error:
            summary = {
                "summary": {"text": "", "evidence": []},
                "observations": _unknown_observations(),
            }
            issues.append(f"model processing failed: {error}")
        pages.append(
            {
                "clean_page": context["clean_page_path"],
                "source_url": source_url,
                **summary,
                "issues": issues,
            }
        )

    destination = snapshot / "page-summaries.json"
    archive_revision(snapshot, destination, "page-summaries")
    destination.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "provenance": provenance(snapshot, source_files(snapshot)),
                "processing": {"provider": provider, "notice": PROCESSING_NOTICE},
                "pages": pages,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    return destination
