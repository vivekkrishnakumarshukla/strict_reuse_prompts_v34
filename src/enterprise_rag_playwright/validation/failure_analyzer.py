from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path

from enterprise_rag_playwright.generation.prompt_library import FAILURE_ANALYZER_SYSTEM, FAILURE_ANALYZER_USER_TEMPLATE
from enterprise_rag_playwright.providers.base import LLMProvider


@dataclass(slots=True)
class FailureSummary:
    category: str = 'unknown'
    summary: str = ''
    failing_file: str = ''
    failing_line: int = 0
    method_name: str = ''
    locator_key: str = ''
    suggested_target_text: str = ''
    likely_page_class: str = ''
    should_retry_dom_lookup: bool = False
    missing_module: str = ''
    import_path: str = ''
    actionable_hint: str = ''

    def to_dict(self) -> dict:
        return asdict(self)


FILE_LINE_PATTERNS = [
    re.compile(r"at .*?\((?P<file>[A-Za-z]:[^:]+|/[^:]+):(?P<line>\d+)"),
    re.compile(r"(?P<file>[A-Za-z]:\\[^:\n]+|/[^:\n]+):(?P<line>\d+)"),
]


def _pick_file_line(text: str) -> tuple[str, int]:
    for pattern in FILE_LINE_PATTERNS:
        match = pattern.search(text)
        if match:
            return match.group('file'), int(match.group('line'))
    return '', 0


def _basic_regex_analysis(validation_error: str, runtime_files: list[Path]) -> FailureSummary:
    text = validation_error or ''
    lowered = text.lower()
    summary = FailureSummary(summary=text[:1200])

    if 'cannot find module' in lowered or 'module not found' in lowered:
        summary.category = 'module_not_found'
        module_match = re.search(r"Cannot find module ['\"](?P<module>[^'\"]+)['\"]", text, flags=re.IGNORECASE)
        if module_match:
            summary.missing_module = module_match.group('module')
            summary.import_path = module_match.group('module')
        if 'base.fixture' in lowered:
            summary.actionable_hint = 'repair fixture import path and ensure base.fixture exists'
    elif 'no tests found' in lowered:
        summary.category = 'collection'
        summary.actionable_hint = 'repair spec file path, test title, or collection filter'
    elif 'syntaxerror' in lowered or 'unexpected token' in lowered or 'cannot use import statement outside a module' in lowered:
        summary.category = 'syntax'
        summary.actionable_hint = 'repair generated js/ts syntax or module style mismatch'
    elif 'cannot read properties of undefined' in lowered and 'goto' in lowered:
        summary.category = 'page_binding'
        summary.actionable_hint = 'ensure page constructor sets this.page and fixture returns page'
    elif 'strict mode violation' in lowered or 'waiting for getby' in lowered or 'locator.fill' in lowered or 'locator.click' in lowered or 'waiting for locator' in lowered:
        summary.category = 'locator_not_found'
        summary.should_retry_dom_lookup = True
        summary.actionable_hint = 'refresh locator from live dom and patch pageObjects'
    elif 'timeout' in lowered:
        summary.category = 'timeout'
        summary.should_retry_dom_lookup = True
        summary.actionable_hint = 'refresh locator from dom, add wait, or repair page transition logic'
    elif 'expect(' in lowered or 'tohave' in lowered or 'assert' in lowered:
        summary.category = 'assertion'
        summary.actionable_hint = 'repair expected text/title/assertion timing'
    elif 'navigation' in lowered or 'net::' in lowered or 'goto' in lowered:
        summary.category = 'navigation'
        summary.actionable_hint = 'repair url/open step or page transition ordering'
    elif '401' in lowered or '403' in lowered or 'storage state' in lowered or 'not logged in' in lowered:
        summary.category = 'auth'
        summary.actionable_hint = 'repair auth bootstrap or login flow'

    file_path, line_no = _pick_file_line(text)
    summary.failing_file = file_path
    summary.failing_line = line_no
    if not summary.failing_file:
        for path in runtime_files:
            if str(path) in text:
                summary.failing_file = str(path)
                break

    method = re.search(r"at\s+(?P<method>[A-Za-z_][A-Za-z0-9_]*)\s*\(", text)
    if method:
        summary.method_name = method.group('method')

    locator_key = re.search(r"_resolveByKey\('(?P<key>[A-Za-z_][A-Za-z0-9_]*)'\)", text)
    if locator_key:
        summary.locator_key = locator_key.group('key')

    wait_for = re.search(r"waiting for .*?(?P<target>(getBy\w+\([^\n\r]+|locator\([^\n\r]+|page\.locator\([^\n\r]+))", text, flags=re.IGNORECASE)
    if wait_for:
        summary.suggested_target_text = wait_for.group('target')[:160]

    if not summary.suggested_target_text:
        quoted = re.findall(r"['\"]([^'\"]{2,120})['\"]", text)
        for item in quoted:
            if '/' in item or item.endswith('.js') or item.endswith('.ts'):
                continue
            if 'base.fixture' in item:
                continue
            summary.suggested_target_text = item
            break

    if summary.failing_file:
        stem = Path(summary.failing_file).stem
        if stem:
            summary.likely_page_class = stem

    if not summary.actionable_hint:
        summary.actionable_hint = 'analyze failing file, imports, locator, and page flow incrementally'
    return summary


def analyze_runtime_failure(provider: LLMProvider, validation_error: str, runtime_files: list[Path]) -> FailureSummary:
    baseline = _basic_regex_analysis(validation_error, runtime_files)
    try:
        payload = provider.complete_json(
            FAILURE_ANALYZER_SYSTEM,
            FAILURE_ANALYZER_USER_TEMPLATE.format(
                validation_error=validation_error[:12000],
                runtime_files='\n'.join(str(path) for path in runtime_files[:20]),
            ),
        )
        if isinstance(payload, dict):
            for key in baseline.to_dict().keys():
                value = payload.get(key)
                if value not in (None, '', 0, False):
                    setattr(baseline, key, value)
    except Exception:
        pass
    return baseline
