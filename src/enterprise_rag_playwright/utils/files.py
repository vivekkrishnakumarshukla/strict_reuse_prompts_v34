from __future__ import annotations

from pathlib import Path
from typing import Iterable

TEXT_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".json", ".yaml", ".yml", ".md", ".txt",
}

def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")

def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")

def append_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(content)

def iter_files(root: Path, extensions: Iterable[str] | None = None):
    allowed = set(extensions or TEXT_EXTENSIONS)
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() in allowed and "node_modules" not in path.parts:
            yield path
