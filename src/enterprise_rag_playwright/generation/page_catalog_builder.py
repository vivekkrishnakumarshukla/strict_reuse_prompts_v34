from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

import orjson

from enterprise_rag_playwright.framework.page_catalog import existing_page_classes, group_snapshots_by_page_class, page_object_file_for_class
from enterprise_rag_playwright.framework.parser import parse_locator_definitions
from enterprise_rag_playwright.framework.patcher import append_locator, ensure_locator_file
from enterprise_rag_playwright.models.domain import DOMElement, FrameworkManifest, RouteSnapshot


def _clean_text(text: str, limit: int = 80) -> str:
    value = re.sub(r'\s+', ' ', text or '').strip()
    return value[:limit]


def _actionable(element: DOMElement) -> bool:
    return element.visible and element.interactive and not element.containerish


def _element_base_name(element: DOMElement) -> str:
    for candidate in [element.element_id, element.test_id, element.name, element.accessible_name, element.label, element.aria_label, element.placeholder, element.title, element.direct_text, element.text]:
        value = _clean_text(candidate)
        if value:
            return value
    return f"{element.tag}_{element.role or 'element'}"


def _to_camel(text: str) -> str:
    tokens = re.findall(r'[A-Za-z0-9]+', text)
    if not tokens:
        return 'generatedLocator'
    head, *tail = tokens[:6]
    return head[:1].lower() + head[1:] + ''.join(token[:1].upper() + token[1:] for token in tail)


def _locator_suffix(element: DOMElement) -> str:
    if element.tag == 'button' or element.role == 'button':
        return 'Button'
    if element.tag == 'a' or element.role == 'link':
        return 'Link'
    if element.tag == 'select' or element.role == 'combobox':
        return 'Select'
    if element.input_type == 'checkbox' or element.role == 'checkbox':
        return 'Checkbox'
    if element.tag == 'textarea':
        return 'Textarea'
    if element.tag == 'input':
        return 'Input'
    return 'Locator'


def _best_selector(element: DOMElement) -> tuple[str, str, float]:
    if element.preferred_xpath and element.xpath_match_count == 1:
        return f"xpath={element.preferred_xpath}", 'xpath', 1.0
    if element.preferred_css and element.css_match_count == 1 and ('#' in element.preferred_css or '[data-' in element.preferred_css or '[name=' in element.preferred_css or '[href=' in element.preferred_css):
        return element.preferred_css, 'css', 0.9
    if element.preferred_xpath:
        return f"xpath={element.preferred_xpath}", 'xpath', 0.75
    if element.preferred_css and ('#' in element.preferred_css or '[data-' in element.preferred_css or '[name=' in element.preferred_css or '[href=' in element.preferred_css):
        return element.preferred_css, 'css', 0.65
    if element.xpath:
        return f"xpath={element.xpath}", 'xpath', 0.55
    return '', 'none', 0.0


def _route_weight(snapshot: RouteSnapshot) -> int:
    path_depth = len([part for part in snapshot.url.split('/') if part])
    return path_depth + len(snapshot.elements)


def _dedupe_elements(elements: Iterable[tuple[RouteSnapshot, DOMElement]]) -> list[tuple[RouteSnapshot, DOMElement]]:
    seen: set[tuple[str, str, str, str]] = set()
    result: list[tuple[RouteSnapshot, DOMElement]] = []
    for snapshot, element in sorted(elements, key=lambda item: _route_weight(item[0]), reverse=True):
        fingerprint = (
            _clean_text(element.element_id or element.name or element.test_id),
            _clean_text(element.accessible_name or element.text),
            _clean_text(element.label or element.aria_label),
            _clean_text(element.placeholder),
        )
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        result.append((snapshot, element))
    return result


def _locator_text_set(locator_file: Path) -> set[str]:
    return {item.value.strip() for item in parse_locator_definitions(locator_file)}


def materialize_page_catalogs(framework_dir: Path, manifest: FrameworkManifest, snapshots: list[RouteSnapshot], report_dir: Path | None = None) -> list[dict]:
    grouped = group_snapshots_by_page_class(snapshots, manifest=manifest, existing_only=True)
    decisions: list[dict] = []
    existing_classes = set(existing_page_classes(manifest))
    for class_name, page_snapshots in grouped.items():
        if class_name not in existing_classes:
            decisions.append({'page_class': class_name, 'status': 'skipped_unmapped_existing_page'})
            continue
        locator_file = page_object_file_for_class(framework_dir, manifest, class_name)
        if not locator_file.exists():
            decisions.append({'page_class': class_name, 'locator_file': str(locator_file), 'status': 'skipped_missing_locator_file'})
            continue
        ensure_locator_file(locator_file)
        locator_text = locator_file.read_text(encoding='utf-8') if locator_file.exists() else ''
        existing_defs = parse_locator_definitions(locator_file)
        existing_keys = {item.key for item in existing_defs}
        existing_values = {item.value.strip() for item in existing_defs}

        # Strict ownership: if the locator file already exists, it is owned by its local prompts/locators.
        # Do not bulk-materialize extra locators into that file from crawl results.
        if locator_file.exists():
            prompt_count = sum(1 for line in locator_text.splitlines() if line.strip().startswith('//'))
            decisions.append({
                'page_class': class_name,
                'locator_file': str(locator_file),
                'status': 'reuse_locked_existing_locator_catalog',
                'existing_locator_count': len(existing_defs),
                'prompt_count': prompt_count,
            })
            continue

        used_keys = set(existing_keys)
        flattened = [(snapshot, element) for snapshot in page_snapshots for element in snapshot.elements if _actionable(element)]
        for snapshot, element in _dedupe_elements(flattened):
            selector, strategy, confidence = _best_selector(element)
            if not selector or confidence < 0.75:
                continue
            if selector in existing_values:
                continue
            key = _to_camel(_element_base_name(element)) + _locator_suffix(element)
            original_key = key
            counter = 2
            while key in used_keys:
                key = f'{original_key}{counter}'
                counter += 1
            used_keys.add(key)
            existing_values.add(selector)
            comment = ' | '.join(item for item in [snapshot.title or class_name, snapshot.url, snapshot.route_template or '', f'strategy={strategy}', f'outerHTML={_clean_text(element.outer_html, 200)}'] if item)
            append_locator(locator_file, key, selector, comment=comment)
            decisions.append({
                'page_class': class_name,
                'locator_file': str(locator_file),
                'locator_key': key,
                'locator_definition': selector,
                'strategy': strategy,
                'url': snapshot.url,
                'tag': element.tag,
                'role': element.role,
                'status': 'materialized',
            })
    if report_dir:
        report_dir.mkdir(parents=True, exist_ok=True)
        (report_dir / 'page_catalog_report.json').write_bytes(orjson.dumps(decisions, option=orjson.OPT_INDENT_2))
    return decisions
