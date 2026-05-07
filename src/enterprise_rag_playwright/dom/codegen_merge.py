from __future__ import annotations

import re
from pathlib import Path

from enterprise_rag_playwright.framework.patcher import append_locator, append_method, ensure_locator_file, ensure_page_file
from enterprise_rag_playwright.utils.files import read_text

ACTION_PATTERN = re.compile(r"await\s+page\.(?P<expr>.*?);")
STRING_PATTERN = re.compile(r"['\"]([^'\"]+)['\"]")


def _slug_key(text: str, suffix: str = 'Locator') -> str:
    tokens = re.findall(r'[A-Za-z0-9]+', text)
    if not tokens:
        return 'generatedLocator'
    head, *tail = tokens[:6]
    return head[:1].lower() + head[1:] + ''.join(token[:1].upper() + token[1:] for token in tail) + suffix


def _definition_from_expr(expr: str) -> tuple[str | None, str]:
    if 'locator(' in expr:
        match = STRING_PATTERN.search(expr)
        if match:
            value = match.group(1)
            return value, _slug_key(value, 'Locator')
    if 'getByRole' in expr:
        role_match = re.search(r"getByRole\(\s*['\"]([^'\"]+)['\"]\s*,\s*(\{.*\})\s*\)", expr)
        if role_match:
            role = role_match.group(1)
            names = STRING_PATTERN.findall(role_match.group(2))
            name = names[0] if names else 'target'
            xpath = f"xpath=//*[(@role='{role}' or self::{role}) and contains(normalize-space(.), '{name}')]"
            return xpath, _slug_key(name, 'Target')
    if 'getByLabel' in expr or 'getByPlaceholder' in expr or 'getByText' in expr:
        match = STRING_PATTERN.search(expr)
        if match:
            text = match.group(1)
            xpath = f"xpath=//*[contains(normalize-space(.), '{text}') or contains(@placeholder, '{text}') or contains(@aria-label, '{text}')]"
            return xpath, _slug_key(text, 'Field')
    return None, 'generatedLocator'


def merge_codegen_file(recorded_file: Path, page_file: Path, locator_file: Path, method_name: str = 'playwrightCodegenFlow') -> None:
    text = read_text(recorded_file)
    ensure_locator_file(locator_file)
    ensure_page_file(page_file, locator_file)

    body_lines: list[str] = ['{']
    locator_cache: dict[str, str] = {}
    for line in text.splitlines():
        match = ACTION_PATTERN.search(line)
        if not match:
            continue
        expr = match.group('expr').strip()
        definition, key = _definition_from_expr(expr)
        action = 'click'
        if '.fill(' in expr:
            action = 'fill'
        elif '.selectOption(' in expr:
            action = 'select'
        elif '.check(' in expr:
            action = 'check'
        elif '.uncheck(' in expr:
            action = 'uncheck'
        if definition and key not in locator_cache:
            append_locator(locator_file, key, definition, comment=f'Merged from Playwright codegen expression: {expr}')
            locator_cache[key] = key
        if action == 'fill':
            body_lines.append(f"    await this._resolveByKey('{key}').fill(value);")
        elif action == 'select':
            body_lines.append(f"    await this._resolveByKey('{key}').selectOption({{ label: value }});")
        elif action == 'check':
            body_lines.append(f"    await this._resolveByKey('{key}').check();")
        elif action == 'uncheck':
            body_lines.append(f"    await this._resolveByKey('{key}').uncheck();")
        else:
            body_lines.append(f"    await this._resolveByKey('{key}').click();")
    body_lines.append('  }')
    append_method(page_file, method_name, ['value'], '\n'.join(body_lines))
