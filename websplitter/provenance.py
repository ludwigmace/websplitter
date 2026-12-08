import hashlib
import json
import shutil
import uuid
from pathlib import Path
from typing import Any


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_files(snapshot: Path) -> list[str]:
    """Return the Crawl Snapshot files that Page Summaries directly depend on."""
    paths = [
        path
        for path in snapshot.joinpath("pages").rglob("*")
        if path.is_file()
        and (path.suffix.lower() == ".md" or path.name.endswith(".metadata.json"))
        and path != snapshot / "pages" / "metadata.json"
    ]
    assets = snapshot / "assets.json"
    if assets.is_file():
        paths.append(assets)
    return sorted(path.relative_to(snapshot).as_posix() for path in paths)


def provenance(snapshot: Path, inputs: list[str]) -> dict[str, Any]:
    manifest = snapshot / "snapshot.json"
    manifest_data = json.loads(manifest.read_text(encoding="utf-8"))
    return {
        "snapshot_id": manifest_data.get("snapshot_id"),
        "inputs": {
            path: _digest(snapshot / path)
            for path in inputs
            if (snapshot / path).is_file()
        },
    }


def artifact_is_current(snapshot: Path, artifact: dict[str, Any]) -> bool:
    recorded = artifact.get("provenance")
    if not isinstance(recorded, dict):
        # Artifacts produced before provenance tracking remain usable as legacy inputs.
        return True
    try:
        manifest_data = json.loads((snapshot / "snapshot.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if recorded.get("snapshot_id") != manifest_data.get("snapshot_id"):
        return False
    inputs = recorded.get("inputs")
    if not isinstance(inputs, dict) or not inputs:
        return False
    snapshot_root = snapshot.resolve()
    for path, digest in inputs.items():
        if not isinstance(path, str) or not isinstance(digest, str):
            return False
        input_path = (snapshot / path).resolve()
        if not input_path.is_relative_to(snapshot_root):
            return False
        if not input_path.is_file() or _digest(input_path) != digest:
            return False
        if path in {"page-summaries.json", "site-proposals.json"}:
            try:
                input_artifact = json.loads(input_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return False
            if not isinstance(input_artifact, dict) or not artifact_is_current(
                snapshot, input_artifact
            ):
                return False
    return True


def status(snapshot: Path, artifact: dict[str, Any]) -> str:
    return "current" if artifact_is_current(snapshot, artifact) else "stale"


def archive_revision(snapshot: Path, artifact: Path, label: str) -> None:
    """Keep the previous editable artifact before regenerating or changing a decision."""
    if not artifact.exists():
        return
    revision = snapshot / "history" / "revisions" / label / uuid.uuid4().hex
    revision.mkdir(parents=True, exist_ok=True)
    destination = revision / artifact.name
    if artifact.is_dir():
        shutil.copytree(artifact, destination)
    else:
        shutil.copy2(artifact, destination)
