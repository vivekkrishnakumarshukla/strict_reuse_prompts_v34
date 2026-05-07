from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import orjson

from enterprise_rag_playwright.dom.capture_catalog import load_capture_catalog
from enterprise_rag_playwright.framework.patcher import ensure_locator_file, upsert_locator
from enterprise_rag_playwright.framework.parser import parse_locator_definitions, parse_locator_prompts


def _normalize(text: str) -> str:
    value = (text or '').strip()
    value = re.sub(r'^locator\s*:\s*', '', value, flags=re.IGNORECASE)
    value = re.sub(r'<([^>]+)>', r'\1', value)
    value = re.sub(r'\b(locator|generate|store|for|the|of|button|input|textbox|field|text|label|link|dropdown|select|combobox)\b', ' ', value, flags=re.IGNORECASE)
    value = re.sub(r'\s+', ' ', value).strip().lower()
    return value


def _prompt_key(prompt: str) -> str:
    prompt = re.sub(r'^locator\s*:\s*', '', prompt, flags=re.IGNORECASE)
    tokens = re.findall(r'[A-Za-z0-9]+', prompt)
    if not tokens:
        return 'generatedLocator'
    head, *tail = tokens[:6]
    base = head[:1].lower() + head[1:] + ''.join(t[:1].upper() + t[1:] for t in tail)
    low = prompt.lower()
    if 'button' in low or 'new' in low:
        return base + 'Button'
    if 'dropdown' in low or 'select' in low or 'combobox' in low:
        return base + 'Select'
    if 'checkbox' in low:
        return base + 'Checkbox'
    if 'text' in low or 'label' in low:
        return base + 'Text'
    return base + 'Input'


def _page_hints(locator_file: Path) -> set[str]:
    stem = locator_file.stem.lower().replace('page', '')
    tokens = {token for token in re.findall(r'[a-z0-9]+', stem) if token}
    if stem:
        tokens.add(stem)
    return tokens


def _prompt_kind(prompt: str) -> str:
    low = prompt.lower()
    if any(word in low for word in ['input', 'textbox', 'field', 'name', 'username', 'password', 'email', 'city', 'address', 'date']):
        return 'input'
    if any(word in low for word in ['dropdown', 'select', 'combobox']):
        return 'select'
    if 'checkbox' in low:
        return 'checkbox'
    if any(word in low for word in ['button', 'link', 'review', 'submit', 'new']):
        return 'click'
    return 'any'


def _event_kind(event: dict[str, Any]) -> str:
    el = event.get('element', {}) or {}
    tag = str(el.get('tag', '')).lower()
    kind = str(event.get('kind', '')).lower()
    if kind in {'input', 'change'}:
        return 'input'
    if tag in {'input', 'textarea'}:
        return 'input'
    if tag == 'select':
        return 'select'
    if str(el.get('role', '')).lower() == 'checkbox' or str(el.get('inputType', '')).lower() == 'checkbox':
        return 'checkbox'
    if tag in {'button', 'a'} or kind == 'click':
        return 'click'
    return 'any'


def _event_haystack(event: dict[str, Any]) -> str:
    el = event.get('element', {}) or {}
    return ' '.join([
        str(event.get('summary_text', '')),
        str(el.get('text', '')),
        str(el.get('directText', '')),
        str(el.get('ariaLabel', '')),
        str(el.get('title', '')),
        str(el.get('placeholder', '')),
        str(el.get('id', '')),
        str(el.get('name', '')),
        str(el.get('href', '')),
        str(event.get('url', '')),
        str(event.get('route_template', '')),
        str(event.get('title', '')),
    ]).lower()


def _token_set(text: str) -> set[str]:
    return {token for token in re.findall(r'[a-z0-9]+', (text or '').lower()) if token}


def _event_matches_page(event: dict[str, Any], page_hints: set[str]) -> bool:
    hay = _event_haystack(event)
    return any(hint and hint in hay for hint in page_hints)


def _selector_from_event(event: dict[str, Any]) -> str:
    selector = str(event.get('selector_xpath', '')).strip()
    if selector:
        return selector
    el = event.get('element', {}) or {}
    raw_xpath = str(el.get('xpath', '')).strip()
    if raw_xpath:
        return f"xpath={raw_xpath}" if not raw_xpath.startswith('xpath=') else raw_xpath
    return ''


def _score_event_for_prompt(prompt: str, event: dict[str, Any], page_hints: set[str]) -> float:
    wanted = _normalize(prompt)
    wanted_tokens = _token_set(wanted)
    hay = _event_haystack(event)
    hay_tokens = _token_set(hay)
    score = float(len(wanted_tokens & hay_tokens))
    if wanted and wanted in hay:
        score += 5.0
    kind = _prompt_kind(prompt)
    event_kind = _event_kind(event)
    if kind == event_kind:
        score += 3.0
    elif kind != 'any' and event_kind == 'any':
        score += 0.5
    if _event_matches_page(event, page_hints):
        score += 3.0
    return score


def _heuristic_xpath(prompt: str) -> str:
    phrase = re.sub(r'^locator\s*:\s*', '', prompt, flags=re.IGNORECASE)
    phrase = re.sub(r'<([^>]+)>', r'\1', phrase).strip()
    safe = phrase.replace('"', '\\"')
    low = phrase.lower().replace("'", "")
    kind = _prompt_kind(prompt)
    if kind == 'input':
        return f"xpath=(//*[@id=\"{safe}\"] | //*[@name=\"{safe}\"] | //input[contains(translate(@placeholder,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'), \"{low}\")])[1]"
    if kind == 'select':
        return f"xpath=(//*[@id=\"{safe}\"] | //*[@name=\"{safe}\"] | //select[contains(translate(@name,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'), \"{low}\")])[1]"
    if kind == 'click':
        return f"xpath=(//*[@id=\"{safe}\"] | //*[@name=\"{safe}\"] | //*[@data-test=\"{safe}\"] | //button[normalize-space()=\"{safe}\"] | //a[normalize-space()=\"{safe}\"])[1]"
    return f"xpath=//*[contains(normalize-space(.), \"{safe}\")][1]"


def _pick_event_for_prompt(prompt: str, remaining_events: list[dict[str, Any]], page_hints: set[str]) -> dict[str, Any] | None:
    if not remaining_events:
        return None
    kind = _prompt_kind(prompt)
    scored = [(_score_event_for_prompt(prompt, event, page_hints), event) for event in remaining_events]
    scored.sort(key=lambda item: (-item[0], int(item[1].get('sequence', 0))))
    if scored and scored[0][0] > 0:
        return scored[0][1]
    same_kind = [event for event in remaining_events if kind == 'any' or _event_kind(event) == kind]
    if same_kind:
        return same_kind[0]
    return remaining_events[0]


def materialize_pageobjects_from_catalog(framework_dir: Path, catalog_path: Path, report_dir: Path | None = None) -> tuple[Path, list[dict[str, Any]]]:
    catalog = load_capture_catalog(catalog_path)
    events = list(catalog.get('events', []))
    decisions: list[dict[str, Any]] = []
    locator_files = sorted(list((framework_dir / 'pageObjects').glob('*.js')) + list((framework_dir / 'pageObjects').glob('*.ts')))

    for locator_file in locator_files:
        ensure_locator_file(locator_file)
        prompts = parse_locator_prompts(locator_file)
        if not prompts:
            decisions.append({'locator_file': str(locator_file), 'status': 'no_locator_prompts_found'})
            continue

        existing_defs = {item.key: item for item in parse_locator_definitions(locator_file)}
        page_hints = _page_hints(locator_file)
        page_events = [event for event in events if _event_matches_page(event, page_hints)]
        global_events = list(events) if not page_events else []
        used_sequences: set[int] = set()

        for prompt_spec in prompts:
            prompt = str(prompt_spec.get('prompt', '')).strip()
            key = str(prompt_spec.get('key_hint', '')).strip() or _prompt_key(prompt)
            if key in existing_defs:
                decisions.append({
                    'locator_file': str(locator_file),
                    'locator_key': key,
                    'prompt': prompt,
                    'status': 'reused_existing_locator',
                })
                continue

            remaining_page = [event for event in page_events if int(event.get('sequence', 0)) not in used_sequences]
            remaining_global = [event for event in global_events if int(event.get('sequence', 0)) not in used_sequences]
            event = _pick_event_for_prompt(prompt, remaining_page, page_hints) or _pick_event_for_prompt(prompt, remaining_global, page_hints)
            selector = _selector_from_event(event) if event else ''
            if not selector:
                selector = _heuristic_xpath(prompt)
            upsert_locator(locator_file, key, selector, comment=f"Prompt owned by file: {prompt}")
            existing_defs[key] = parse_locator_definitions(locator_file)[-1] if parse_locator_definitions(locator_file) else existing_defs.get(key)
            if event:
                used_sequences.add(int(event.get('sequence', 0)))
            decisions.append({
                'locator_file': str(locator_file),
                'locator_key': key,
                'prompt': prompt,
                'selector': selector,
                'source_sequence': int(event.get('sequence', 0)) if event else 0,
                'status': 'materialized_from_guided_capture' if event else 'materialized_from_heuristic_prompt',
            })

    report_path = (report_dir or framework_dir).resolve() / 'guided_catalog_materialization_report.json'
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_bytes(orjson.dumps(decisions, option=orjson.OPT_INDENT_2))
    return report_path, decisions
