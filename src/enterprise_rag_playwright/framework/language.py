from __future__ import annotations

import os
from pathlib import Path

from enterprise_rag_playwright.config import normalize_programming_language


def configured_programming_language() -> str:
    return normalize_programming_language(os.getenv("PROGRAMMING_LANGUAGE", "javascript"))


def extension_for_language(language: str) -> str:
    normalized = normalize_programming_language(language)
    if normalized == "typescript":
        return ".ts"
    return ".js"


def module_style_for_language(language: str) -> str:
    normalized = normalize_programming_language(language)
    return "esm" if normalized == "typescript" else "commonjs"


def detect_existing_source_extension(framework_dir: Path, manifest=None) -> str | None:
    files: list[str] = []
    if manifest is not None:
        files.extend(getattr(manifest, "page_files", []) or [])
        files.extend(getattr(manifest, "page_object_files", []) or [])
        fixtures_dir = getattr(manifest, "fixtures_dir", "")
        if fixtures_dir:
            files.extend(str(p) for p in Path(fixtures_dir).glob("*"))
    else:
        for folder in ("pages", "pageObjects", "testFixtures", "tests"):
            base = framework_dir / folder
            if base.exists():
                files.extend(str(p) for p in base.rglob("*") if p.is_file())
    for suffix in (".js", ".ts"):
        if any(str(f).endswith(suffix) for f in files):
            return suffix
    if (framework_dir / "playwright.config.js").exists() or (framework_dir / "playwright.config.cjs").exists():
        return ".js"
    if (framework_dir / "tsconfig.json").exists() or (framework_dir / "playwright.config.ts").exists():
        return ".ts"
    return None


def selected_source_extensions(framework_dir: Path | None = None, manifest=None) -> set[str]:
    configured = configured_programming_language()
    if configured in {"javascript", "typescript"}:
        return {extension_for_language(configured)}
    if framework_dir is not None:
        detected = detect_existing_source_extension(framework_dir, manifest)
        if detected:
            return {detected}
    return {".js"}


def preferred_extension(framework_dir: Path, manifest=None) -> str:
    configured = configured_programming_language()
    if configured in {"javascript", "typescript"}:
        return extension_for_language(configured)
    detected = detect_existing_source_extension(framework_dir, manifest)
    if detected:
        return detected
    return ".js"
