from __future__ import annotations

from pathlib import Path
import orjson

def write_json_report(name: str, payload: object, output_dir: Path) -> Path:
    target = output_dir / "reports" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(orjson.dumps(payload, option=orjson.OPT_INDENT_2))
    return target

def write_unmapped_report(decisions, output_dir: Path) -> Path:
    unmapped = [item.to_dict() for item in decisions if item.is_unmapped]
    return write_json_report("unmapped_steps.json", unmapped, output_dir)
