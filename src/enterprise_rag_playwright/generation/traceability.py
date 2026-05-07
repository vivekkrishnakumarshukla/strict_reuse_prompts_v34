from __future__ import annotations

from pathlib import Path
import orjson

from enterprise_rag_playwright.models.domain import GenerationDecision

def write_traceability(decisions, output_dir: Path) -> Path:
    target = output_dir / "reports" / "traceability.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(orjson.dumps([item.to_dict() for item in decisions], option=orjson.OPT_INDENT_2))
    return target
