from __future__ import annotations

from pathlib import Path
from typing import Dict, List

from enterprise_rag_playwright.framework.language import selected_source_extensions
from enterprise_rag_playwright.utils.files import iter_files


def categorize_file(path: Path) -> str:
    normalized = "/".join(path.parts).lower()
    if "/pages/" in normalized:
        return "page_methods"
    if "/pageobjects/" in normalized:
        return "page_locators"
    if "/tests/" in normalized:
        return "test"
    if "/testfixtures/" in normalized or "/fixtures/" in normalized:
        return "fixture"
    if "/utils/" in normalized:
        return "utility"
    if path.suffix.lower() in {".md", ".txt"}:
        return "document"
    return "code"


def scan_framework_files(framework_dir: Path) -> List[Dict[str, str]]:
    files: List[Dict[str, str]] = []
    allowed_exts = selected_source_extensions(framework_dir)
    for path in iter_files(framework_dir):
        if path.suffix.lower() in {'.js', '.ts', '.jsx', '.tsx'} and path.suffix.lower() not in allowed_exts:
            continue
        files.append({
            "file_path": str(path),
            "relative_path": str(path.relative_to(framework_dir)),
            "category": categorize_file(path),
        })
    return sorted(files, key=lambda item: item["relative_path"])
