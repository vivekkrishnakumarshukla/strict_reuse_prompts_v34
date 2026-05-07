from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import orjson


def _normalize_prompt(text: str) -> str:
    value = (text or '').strip().lstrip('/').strip()
    value = re.sub(r'^locator\s*:\s*', '', value, flags=re.IGNORECASE)
    value = re.sub(r'<([^>]+)>', r'\1', value)
    value = re.sub(r'\b(locator|generate|store|for|the|of|button|input|textbox|field|text|label|link|dropdown|select|combobox)\b', ' ', value, flags=re.IGNORECASE)
    value = re.sub(r'\s+', ' ', value).strip().lower()
    return value


def _event_text(event: dict[str, Any]) -> str:
    el = event.get('element', {}) or {}
    return ' '.join(
        str(part or '') for part in [
            el.get('text', ''),
            el.get('directText', ''),
            el.get('ariaLabel', ''),
            el.get('title', ''),
            el.get('placeholder', ''),
            el.get('id', ''),
            el.get('name', ''),
            el.get('href', ''),
        ]
    )


def _reduce_consecutive_duplicates(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    reduced: list[dict[str, Any]] = []
    previous_signature: tuple[str, str, str, str] | None = None
    for event in events:
        el = event.get('element', {}) or {}
        signature = (
            str(event.get('kind', '')),
            str(event.get('url', '')),
            str(el.get('xpath', '')),
            str(el.get('css', '')),
        )
        if signature == previous_signature:
            continue
        reduced.append(event)
        previous_signature = signature
    return reduced


def save_captured_locators(session_path: Path, output_path: Path) -> Path:
    payload = orjson.loads(session_path.read_bytes()) if session_path.exists() else {'captured_events': []}
    raw_events = payload.get('captured_events', [])
    events = _reduce_consecutive_duplicates(list(raw_events))
    catalog: dict[str, Any] = {'events': [], 'event_count': 0}
    for index, event in enumerate(events, start=1):
        el = event.get('element', {}) or {}
        xpath = str(el.get('xpath', '')).strip()
        css = str(el.get('css', '')).strip()
        selector_xpath = f"xpath={xpath}" if xpath and not xpath.startswith('xpath=') else xpath
        catalog['events'].append({
            'sequence': index,
            'url': event.get('url', ''),
            'title': event.get('title', ''),
            'route_template': event.get('routeTemplate', ''),
            'kind': event.get('kind', ''),
            'selector_xpath': selector_xpath,
            'selector_css': css,
            'summary_text': _event_text(event),
            'outer_html': el.get('outerHTML', ''),
            'element': el,
        })
    catalog['event_count'] = len(catalog['events'])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(orjson.dumps(catalog, option=orjson.OPT_INDENT_2))
    return output_path


def load_capture_catalog(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {'events': [], 'event_count': 0}
    return orjson.loads(path.read_bytes())
