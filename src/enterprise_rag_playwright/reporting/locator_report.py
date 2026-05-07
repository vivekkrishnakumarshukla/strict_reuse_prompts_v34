from __future__ import annotations

from pathlib import Path

import orjson
import yaml

from enterprise_rag_playwright.models.domain import RouteSnapshot


def build_locator_report(snapshots: list[RouteSnapshot]) -> dict:
    pages = []
    for snap in snapshots:
        pages.append({
            'url': snap.url,
            'route_template': snap.route_template,
            'title': snap.title,
            'discovery_source': snap.discovery_source,
            'discovered_links': snap.discovered_links,
            'elements': [
                {
                    'tag': el.tag,
                    'role': el.role,
                    'accessible_name': el.accessible_name,
                    'text': el.text,
                    'id': el.element_id,
                    'name': el.name,
                    'test_id': el.test_id,
                    'css_path': el.css_path,
                    'xpath': el.xpath,
                    'js_path': el.js_path,
                    'outer_html': el.outer_html,
                }
                for el in snap.elements
            ],
        })
    return {'pages': pages, 'page_count': len(pages)}


def write_locator_reports(snapshots: list[RouteSnapshot], output_dir: Path):
    output_dir.mkdir(parents=True, exist_ok=True)
    payload = build_locator_report(snapshots)
    json_path = output_dir / 'locator_report.json'
    yaml_path = output_dir / 'locator_report.yaml'
    md_path = output_dir / 'locator_report.md'
    json_path.write_bytes(orjson.dumps(payload, option=orjson.OPT_INDENT_2))
    yaml_path.write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding='utf-8')
    lines = ['# Locator report', '']
    for page in payload['pages']:
        lines.append(f"## {page['title'] or page['url']}")
        lines.append(f"- URL: {page['url']}")
        if page.get('route_template'):
            lines.append(f"- Route template: {page['route_template']}")
        if page.get('discovery_source'):
            lines.append(f"- Discovery source: {page['discovery_source']}")
        lines.append(f"- Elements: {len(page['elements'])}")
        lines.append('')
    md_path.write_text('\n'.join(lines), encoding='utf-8')
    return json_path, yaml_path, md_path
