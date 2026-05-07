from __future__ import annotations

import json
import re
from typing import Any

def robust_json_loads(text: str) -> Any:
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    fenced = re.findall(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    for block in fenced:
        try:
            return json.loads(block.strip())
        except json.JSONDecodeError:
            continue

    for pattern in [r"(\{.*\})", r"(\[.*\])"]:
        match = re.search(pattern, text, flags=re.DOTALL)
        if match:
            candidate = match.group(1)
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                continue

    raise ValueError("Unable to parse JSON from model output")
