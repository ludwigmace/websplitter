import json
import re
from typing import Any


def parse_json_object(response: str) -> dict[str, Any]:
    """Parse a model response containing a plain or fenced JSON object."""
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
