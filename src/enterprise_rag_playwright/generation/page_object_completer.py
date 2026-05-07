from __future__ import annotations

import json
import re
from pathlib import Path
from typing import List

from enterprise_rag_playwright.framework.parser import PageMethod, parse_locator_definitions
from enterprise_rag_playwright.framework.patcher import append_method, ensure_expect_import, ensure_locator_import, ensure_page_file, replace_method_body, upsert_locator
from enterprise_rag_playwright.models.domain import LocatorCandidate, StepAction
from enterprise_rag_playwright.providers.base import LLMProvider
from enterprise_rag_playwright.utils.files import read_text


def _keywords(text: str) -> set[str]:
    expanded = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', text or '')
    return {token.lower() for token in re.findall(r'[A-Za-z0-9]+', expanded) if len(token) > 2}


def _default_method_name(step: StepAction) -> str:
    target = step.target or step.expected or step.raw_text
    tokens = re.findall(r'[A-Za-z0-9]+', target)
    if not tokens:
        return 'performStep'
    if step.action == 'navigate':
        return 'open'
    prefix_map = {
        'click': 'click',
        'fill': 'enter',
        'select': 'select',
        'assert_title': 'verifyTitle',
        'assert_text': 'verify',
        'wait': 'waitFor',
        'check': 'check',
        'uncheck': 'uncheck',
    }
    prefix = prefix_map.get(step.action, 'perform')
    normalized: list[str] = []
    for token in tokens[:6]:
        lower = token.lower()
        if lower in {'button', 'field', 'input', 'text', 'textbox', 'page'}:
            continue
        normalized.append(token[:1].upper() + token[1:])
    if not normalized:
        normalized = [tokens[0][:1].upper() + tokens[0][1:]]
    return prefix + ''.join(normalized)


def _locator_suffix_from_text(text: str, step: StepAction) -> str:
    lower = (text or '').lower()
    if step.action in {'click'} or 'button' in lower or 'submit' in lower or 'review' in lower:
        return 'Button'
    if step.action in {'fill', 'set_date'} or any(token in lower for token in ['input', 'textbox', 'field', 'username', 'password', 'name', 'date', 'calendar']):
        return 'Input'
    if step.action == 'select' or 'dropdown' in lower or 'select' in lower:
        return 'Select'
    if 'checkbox' in lower:
        return 'Checkbox'
    if 'link' in lower:
        return 'Link'
    return 'Locator'


def _locator_key_for_step(step: StepAction, method_name: str) -> str:
    if step.action == 'navigate':
        return 'pageRootLocator'
    basis = step.target or step.expected or step.raw_text or method_name
    tokens = re.findall(r'[A-Za-z0-9]+', basis)
    if not tokens:
        tokens = re.findall(r'[A-Za-z0-9]+', method_name) or ['generated']
    lowered = [token.lower() for token in tokens[:6] if token.lower() not in {'the', 'a', 'an', 'to', 'on', 'of'}]
    if not lowered:
        lowered = ['generated']
    head = lowered[0]
    tail = ''.join(token[:1].upper() + token[1:] for token in lowered[1:])
    return head + tail + _locator_suffix_from_text(basis, step)


def _selector_from_summary(summary: dict, step: StepAction) -> str:
    preferred_xpath = summary.get('preferred_xpath') or ''
    preferred_css = summary.get('preferred_css') or ''
    xpath = summary.get('xpath') or ''
    css_path = summary.get('css_path') or ''
    xpath_match_count = int(summary.get('xpath_match_count') or 0)
    css_match_count = int(summary.get('css_match_count') or 0)

    def stable_css(value: str) -> bool:
        return bool(value and ('#' in value or '[data-' in value or '[name=' in value or '[href=' in value))

    if preferred_xpath and xpath_match_count == 1:
        return f"xpath={preferred_xpath}"
    if preferred_css and css_match_count == 1 and stable_css(preferred_css):
        return preferred_css
    if preferred_xpath:
        return f"xpath={preferred_xpath}"
    if preferred_css and stable_css(preferred_css):
        return preferred_css
    if xpath:
        return f"xpath={xpath}"
    if css_path and stable_css(css_path):
        return css_path
    return _heuristic_locator_definition(step)


def _descriptor_from_candidate(candidate: LocatorCandidate, step: StepAction) -> str:
    summary = candidate.element_summary or {}
    return _selector_from_summary(summary, step)


def _sanitize_phrase(value: str) -> str:
    phrase = re.sub(r'^(click|tap|press|enter|type|fill|select|choose|verify|assert|check|uncheck|wait for)\s+', '', value or '', flags=re.IGNORECASE).strip()
    phrase = re.sub(r'\s+', ' ', phrase)
    angle = re.search(r'<([^>]+)>', phrase)
    if angle:
        phrase = angle.group(1).strip()
    return phrase


def _heuristic_locator_definition(step: StepAction) -> str:
    phrase = _sanitize_phrase(step.target or step.expected or step.raw_text)
    safe = phrase.replace("'", "\\'")
    low = phrase.lower()
    if step.action in {'click', 'check', 'uncheck'}:
        return f"xpath=(//*[@id='{safe}'] | //*[@name='{safe}'] | //*[@data-test='{safe}'] | //button[normalize-space()='{safe}'] | //a[normalize-space()='{safe}'])[1]"
    if step.action == 'fill':
        return f"xpath=(//*[@id='{safe}'] | //*[@name='{safe}'] | //*[@data-test='{safe}'] | //input[contains(translate(@placeholder, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), '{low}')])[1]"
    if step.action == 'select':
        return f"xpath=(//*[@id='{safe}'] | //*[@name='{safe}'] | //select[contains(translate(@name, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), '{low}')])[1]"
    if step.action == 'assert_text':
        return f"xpath=//*[contains(normalize-space(.), '{safe}')]"
    return 'body'


def _best_existing_locator_key(step: StepAction, locator_file: Path, existing_method: PageMethod | None = None, locator_candidates: List[LocatorCandidate] | None = None) -> str | None:
    locators = parse_locator_definitions(locator_file)
    if not locators:
        return None
    candidate_selectors = {item.locator.strip() for item in (locator_candidates or []) if item.locator}
    step_terms = _keywords(' '.join([step.target or '', step.expected or '', step.raw_text or '', _sanitize_phrase(step.raw_text)]))
    if existing_method:
        step_terms |= _keywords(existing_method.method_name)
    best_score = 0.0
    best_key = None
    for locator in locators:
        value = locator.value.strip()
        if value in candidate_selectors:
            return locator.key
        key_terms = _keywords(locator.key) | _keywords(locator.comment) | _keywords(locator.value)
        score = float(len(step_terms & key_terms))
        if locator.key.lower() in (step.target or '').lower():
            score += 2.0
        if _sanitize_phrase(step.target or step.raw_text).lower() in value.lower():
            score += 1.5
        if score > best_score:
            best_score = score
            best_key = locator.key
    return best_key if best_score > 0 else None


def _build_method_body(step: StepAction, locator_key: str) -> str:
    if step.action == 'navigate':
        return "\n".join(['{', "    await this.page.goto(url);", "    await this.page.waitForLoadState('domcontentloaded');", '  }'])
    if step.action == 'assert_title':
        expected = step.expected or step.raw_text
        return "\n".join(['{', f"    await expect(this.page).toHaveTitle(new RegExp({json.dumps(expected)}, 'i'));", '  }'])
    if step.action == 'assert_text':
        expected = step.expected or step.raw_text
        return "\n".join(['{', f"    await expect(this._resolveByKey('{locator_key}')).toContainText(expectedText || {json.dumps(expected)});", '  }'])
    if step.action == 'fill':
        return "\n".join(['{', f"    await this._resolveByKey('{locator_key}').fill(value);", '  }'])
    if step.action == 'set_date':
        return "\n".join([
            '{',
            f"    const locator = this._resolveByKey('{locator_key}');",
            "    try {",
            "      await locator.fill(value);",
            "    } catch (error) {",
            "      await locator.click();",
            "      await locator.press('Control+A').catch(() => {});",
            "      await locator.press('Meta+A').catch(() => {});",
            "      await locator.fill(value);",
            "    }",
            '  }'
        ])
    if step.action == 'select':
        return "\n".join([
            '{',
            f"    const locator = this._resolveByKey('{locator_key}');",
            "    if (value && typeof value === 'object') {",
            "      await locator.selectOption(value);",
            "      return;",
            "    }",
            "    const raw = String(value ?? '').trim();",
            "    const modeMatch = raw.match(/^(value|label|index)\\s*:\\s*(.+)$/i);",
            "    if (modeMatch) {",
            "      const mode = modeMatch[1].toLowerCase();",
            "      const payload = modeMatch[2];",
            "      if (mode === 'value') { await locator.selectOption(payload); return; }",
            "      if (mode === 'label') { await locator.selectOption({ label: payload }); return; }",
            "      if (mode === 'index') { await locator.selectOption({ index: Number(payload) }); return; }",
            "    }",
            "    if (/^\\d+$/.test(raw)) {",
            "      await locator.selectOption({ index: Number(raw) });",
            "      return;",
            "    }",
            "    try {",
            "      await locator.selectOption({ label: raw });",
            "    } catch (error) {",
            "      await locator.selectOption(raw);",
            "    }",
            '  }'
        ])
    if step.action == 'wait':
        return "\n".join(['{', f"    await this._resolveByKey('{locator_key}').waitFor();", '  }'])
    if step.action == 'check':
        return "\n".join(['{', f"    await this._resolveByKey('{locator_key}').check();", '  }'])
    if step.action == 'uncheck':
        return "\n".join(['{', f"    await this._resolveByKey('{locator_key}').uncheck();", '  }'])
    return "\n".join(['{', f"    await this._resolveByKey('{locator_key}').click();", '  }'])


def complete_or_create_method(
    provider: LLMProvider,
    step: StepAction,
    class_name: str,
    page_file: Path,
    locator_file: Path,
    existing_method: PageMethod | None,
    locator_candidates: List[LocatorCandidate],
    allow_create_method: bool = True,
) -> dict:
    ensure_page_file(page_file, locator_file)
    locator_export_name = ensure_locator_import(page_file, locator_file)
    method_name = existing_method.method_name if existing_method else _default_method_name(step)
    locator_text = read_text(locator_file) if locator_file.exists() else ''
    existing_locator_key = _best_existing_locator_key(step, locator_file, existing_method=existing_method, locator_candidates=locator_candidates)
    locator_key = existing_locator_key or _locator_key_for_step(step, method_name)
    locator_definition = _descriptor_from_candidate(locator_candidates[0], step) if locator_candidates else _heuristic_locator_definition(step)
    method_body = _build_method_body(step, locator_key)
    explanation = 'Deterministic page method generated or completed with strict locator reuse from pageObjects.'

    if not existing_locator_key:
        upsert_locator(locator_file, locator_key, locator_definition, comment=f'Generated for step: {step.raw_text}')
    if 'expect(' in method_body:
        ensure_expect_import(page_file)
    method_created = False
    if existing_method:
        replace_method_body(page_file, existing_method.method_name, method_body)
        method_name = existing_method.method_name
        method_created = True
    elif allow_create_method:
        if step.action in {'fill', 'select', 'set_date'}:
            params = ['value']
        elif step.action == 'assert_text':
            params = ['expectedText']
        elif step.action == 'navigate':
            params = ['url']
        else:
            params = []
        append_method(page_file, method_name, params, method_body)
        method_created = True
    return {
        'locator_key': existing_locator_key or locator_key,
        'locator_definition': locator_definition,
        'method_name': method_name,
        'method_body': method_body,
        'explanation': explanation,
        'locator_export_name': locator_export_name,
        'method_created': method_created,
    }
