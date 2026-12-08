import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def _opencode_command() -> list[str]:
    executable = shutil.which("opencode")
    if executable is None:
        raise RuntimeError("OpenCode CLI was not found; configure OpenCode before summarizing")
    if os.name == "nt" and executable.lower().endswith((".ps1", ".cmd", ".bat")):
        powershell = shutil.which("pwsh") or shutil.which("powershell")
        if powershell is None:
            raise RuntimeError("PowerShell is required to run the installed OpenCode CLI")
        return [powershell, "-NoLogo", "-NoProfile", "-File", executable]
    return [executable]


def _text_from_events(output: str) -> str:
    text_parts = []
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        part = event.get("part")
        if event.get("type") == "text" and isinstance(part, dict):
            text = part.get("text")
            if isinstance(text, str):
                text_parts.append(text)
    if not text_parts:
        raise RuntimeError("OpenCode returned no text response")
    return "".join(text_parts)


class OpenCodeModel:
    """Send prompts through the model provider configured for OpenCode."""

    def __init__(self, title: str = "Generate evidence-based Page Summary"):
        self.title = title

    def __call__(self, prompt: str) -> str:
        with tempfile.TemporaryDirectory(prefix="websplitter-summary-") as directory:
            prompt_file = Path(directory) / "summary-prompt.txt"
            prompt_file.write_text(prompt, encoding="utf-8")
            command = [
                *_opencode_command(),
                "run",
                "--format",
                "json",
                "--title",
                self.title,
                "--file",
                str(prompt_file),
                "Follow the attached instructions and return only the requested JSON object.",
            ]
            try:
                result = subprocess.run(
                    command,
                    capture_output=True,
                    check=False,
                    text=True,
                    encoding="utf-8",
                    timeout=300,
                )
            except (OSError, subprocess.SubprocessError) as error:
                raise RuntimeError(f"OpenCode could not process the summary: {error}") from error
        if result.returncode:
            detail = result.stderr.strip() or f"OpenCode exited with status {result.returncode}"
            raise RuntimeError(detail)
        return _text_from_events(result.stdout)
