from __future__ import annotations

from pathlib import Path

from enterprise_rag_playwright.framework.page_catalog import existing_page_classes, page_file_for_class, page_object_file_for_class
from enterprise_rag_playwright.framework.patcher import ensure_locator_file, ensure_locator_import, ensure_page_file
from enterprise_rag_playwright.models.domain import FrameworkManifest


def scaffold_page_objects(
    framework_dir: Path,
    manifest: FrameworkManifest,
    page_catalog_decisions: list[dict],
    required_classes: list[str] | None = None,
) -> list[dict]:
    decisions: list[dict] = []
    classes = set(existing_page_classes(manifest))
    classes.update(class_name for class_name in (required_classes or []) if class_name in classes)

    for class_name in sorted(classes):
        locator_file = page_object_file_for_class(framework_dir, manifest, class_name)
        page_file = page_file_for_class(framework_dir, manifest, class_name)
        if not locator_file.exists() or not page_file.exists():
            decisions.append({
                'page_class': class_name,
                'page_file': str(page_file),
                'locator_file': str(locator_file),
                'status': 'skipped_missing_existing_pair',
            })
            continue
        ensure_locator_file(locator_file)
        ensure_page_file(page_file, locator_file)
        ensure_locator_import(page_file, locator_file)
        decisions.append({
            'page_class': class_name,
            'page_file': str(page_file),
            'locator_file': str(locator_file),
            'status': 'normalized_existing_pair',
        })
    return decisions
