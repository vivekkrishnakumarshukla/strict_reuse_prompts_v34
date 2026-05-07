from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterable

from enterprise_rag_playwright.dom.crawler import load_dom_inventory
from enterprise_rag_playwright.dom.resolver import resolve_locator_candidates
from enterprise_rag_playwright.framework.patcher import ensure_locator_file, ensure_page_file, ensure_expect_import, upsert_locator
from enterprise_rag_playwright.generation.page_object_completer import _descriptor_from_candidate
from enterprise_rag_playwright.generation.prompt_library import (
    AUTOFIX_RUNTIME_SYSTEM,
    AUTOFIX_RUNTIME_USER_TEMPLATE,
    AUTOFIX_SPEC_SYSTEM,
    AUTOFIX_SPEC_USER_TEMPLATE,
)
from enterprise_rag_playwright.models.domain import StepAction
from enterprise_rag_playwright.providers.base import LLMProvider
from enterprise_rag_playwright.utils.files import read_text, write_text
from enterprise_rag_playwright.validation.failure_analyzer import FailureSummary


def _module_path(from_file: Path, target_file: Path) -> str:
    module_path = os.path.relpath(target_file, start=from_file.parent).replace('\\', '/')
    if not module_path.startswith('.'):
        module_path = './' + module_path
    if module_path.endswith('.js') or module_path.endswith('.ts'):
        module_path = module_path[:-3]
    return module_path


def _paired_context(file_path: Path) -> str:
    paired = None
    if 'pages' in file_path.parts:
        paired = file_path.parent.parent / 'pageObjects' / file_path.name
    elif 'pageObjects' in file_path.parts:
        paired = file_path.parent.parent / 'pages' / file_path.name
    if paired and paired.exists():
        return read_text(paired)[:12000]
    return ''


def _build_step(summary: FailureSummary) -> StepAction:
    raw = summary.suggested_target_text or summary.summary or summary.method_name or 'repair failing locator'
    action = 'click'
    lower = raw.lower()
    if 'fill' in lower or 'textbox' in lower or 'input' in lower:
        action = 'fill'
    elif 'select' in lower or 'dropdown' in lower:
        action = 'select'
    elif 'title' in lower:
        action = 'assert_title'
    elif 'text' in lower or 'visible' in lower:
        action = 'assert_text'
    target = summary.suggested_target_text or summary.method_name or raw
    if summary.locator_key and not summary.suggested_target_text:
        target = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', summary.locator_key)
    return StepAction(index=0, raw_text=raw, action=action, target=target, page_hint=summary.likely_page_class)


def _dom_context(workspace_dir: Path, summary: FailureSummary) -> tuple[str, str | None]:
    snapshots = load_dom_inventory(workspace_dir)
    if not snapshots:
        return '', None
    step = _build_step(summary)
    scoped = snapshots
    if summary.likely_page_class:
        token = summary.likely_page_class.replace('Page', '').lower()
        page_specific = [snap for snap in snapshots if token in f"{snap.title} {snap.url} {snap.route_template or ''}".lower()]
        if page_specific:
            scoped = page_specific
    candidates = resolve_locator_candidates(step, scoped, top_k=8)
    if not candidates:
        candidates = resolve_locator_candidates(step, snapshots, top_k=8)
    if not candidates:
        return '', None
    lines = [
        f"{idx}. strategy={cand.strategy} locator={cand.locator} score={cand.score:.2f} reason={cand.reason}"
        for idx, cand in enumerate(candidates[:8], start=1)
    ]
    return '\n'.join(lines), _descriptor_from_candidate(candidates[0], step)


def _ensure_base_fixture(framework_dir: Path, ext: str) -> Path:
    fixture_dir = framework_dir / 'testFixtures'
    fixture_dir.mkdir(parents=True, exist_ok=True)
    fixture_file = fixture_dir / f'base.fixture{ext}'
    if fixture_file.exists():
        return fixture_file
    if ext == '.ts':
        content = "import { test as base, expect } from '@playwright/test';\n\nexport const test = base.extend({\n  app: async ({ page, context }, use) => {\n    await use({ page, context });\n  },\n});\n\nexport { expect };\n"
    else:
        content = "const { test: base, expect } = require('@playwright/test');\n\nconst test = base.extend({\n  app: async ({ page, context }, use) => {\n    await use({ page, context });\n  },\n});\n\nmodule.exports = { test, expect };\n"
    write_text(fixture_file, content)
    return fixture_file


def _rewrite_spec_imports(spec_path: Path, framework_dir: Path) -> bool:
    text = read_text(spec_path)
    before = text
    ext = spec_path.suffix
    fixture_file = _ensure_base_fixture(framework_dir, ext)
    fixture_module = _module_path(spec_path, fixture_file)

    if ext == '.ts':
        if re.search(r"import\s+\{[^}]*test[^}]*\}\s+from\s+['\"][^'\"]*base\.fixture[^'\"]*['\"]", text):
            text = re.sub(r"import\s+\{[^}]*test[^}]*\}\s+from\s+['\"][^'\"]*base\.fixture[^'\"]*['\"]\s*;", f"import {{ test, expect }} from '{fixture_module}';", text)
        else:
            text = f"import {{ test, expect }} from '{fixture_module}';\n" + text
    else:
        if re.search(r"require\(['\"][^'\"]*base\.fixture[^'\"]*['\"]\)", text):
            text = re.sub(r"const\s+\{\s*test(?:\s*,\s*expect)?\s*\}\s*=\s*require\(['\"][^'\"]*base\.fixture[^'\"]*['\"]\);", f"const {{ test, expect }} = require('{fixture_module}');", text)
        else:
            text = f"const {{ test, expect }} = require('{fixture_module}');\n" + text

    page_dir = framework_dir / 'pages'
    for page_file in sorted(page_dir.glob(f'*{ext}')):
        class_name = page_file.stem
        module_path = _module_path(spec_path, page_file)
        if ext == '.ts':
            pattern = rf"import\s+\{{\s*{re.escape(class_name)}\s*\}}\s+from\s+['\"][^'\"]+['\"]\s*;"
            replacement = f"import {{ {class_name} }} from '{module_path}';"
            if re.search(pattern, text):
                text = re.sub(pattern, replacement, text)
        else:
            pattern = rf"const\s+\{{\s*{re.escape(class_name)}\s*\}}\s*=\s*require\(['\"][^'\"]+['\"]\);"
            replacement = f"const {{ {class_name} }} = require('{module_path}');"
            if re.search(pattern, text):
                text = re.sub(pattern, replacement, text)
    if text != before:
        write_text(spec_path, text if text.endswith('\n') else text + '\n')
        return True
    return False


def _refresh_locator_from_dom(locator_file: Path, provider: LLMProvider, summary: FailureSummary, workspace_dir: Path) -> bool:
    if not summary.locator_key:
        return False
    before = read_text(locator_file)
    ensure_locator_file(locator_file)
    _, selector = _dom_context(workspace_dir, summary)
    if selector:
        upsert_locator(locator_file, summary.locator_key, selector, comment=f'Autofixed from runtime failure: {summary.category}')
    return read_text(locator_file) != before


def _repair_locator_file(file_path: Path, provider: LLMProvider, summary: FailureSummary, validation_error: str, workspace_dir: Path) -> bool:
    before = read_text(file_path)
    ensure_locator_file(file_path)
    changed = _refresh_locator_from_dom(file_path, provider, summary, workspace_dir)
    current = read_text(file_path)
    dom_context, selector = _dom_context(workspace_dir, summary)
    repaired = provider.complete_text(
        AUTOFIX_RUNTIME_SYSTEM,
        AUTOFIX_RUNTIME_USER_TEMPLATE.format(
            failure_summary=summary.to_dict(),
            validation_error=validation_error[:12000],
            dom_context=(dom_context + (f"\nPreferred selector: {selector}" if selector else '')) or 'No live DOM candidates available.',
            paired_context=_paired_context(file_path),
            content=current[:24000],
        ),
    ).strip()
    if repaired and repaired != current.strip():
        write_text(file_path, repaired if repaired.endswith('\n') else repaired + '\n')
        return True
    return changed or (read_text(file_path) != before)


def _repair_page_file(file_path: Path, provider: LLMProvider, summary: FailureSummary, validation_error: str, workspace_dir: Path) -> bool:
    before = read_text(file_path)
    locator_file = file_path.parent.parent / 'pageObjects' / file_path.name
    if locator_file.exists():
        ensure_page_file(file_path, locator_file)
    ensure_expect_import(file_path)
    normalized = read_text(file_path)
    dom_context, selector = _dom_context(workspace_dir, summary)
    repaired = provider.complete_text(
        AUTOFIX_RUNTIME_SYSTEM,
        AUTOFIX_RUNTIME_USER_TEMPLATE.format(
            failure_summary=summary.to_dict(),
            validation_error=validation_error[:12000],
            dom_context=(dom_context + (f"\nPreferred selector: {selector}" if selector else '')) or 'No live DOM candidates available.',
            paired_context=_paired_context(file_path),
            content=normalized[:24000],
        ),
    ).strip()
    if repaired and repaired != normalized.strip():
        write_text(file_path, repaired if repaired.endswith('\n') else repaired + '\n')
    return read_text(file_path) != before


def _repair_spec_file(file_path: Path, framework_dir: Path, provider: LLMProvider, summary: FailureSummary, validation_error: str) -> bool:
    before = read_text(file_path)
    changed = _rewrite_spec_imports(file_path, framework_dir)
    current = read_text(file_path)
    repaired = provider.complete_text(
        AUTOFIX_SPEC_SYSTEM,
        AUTOFIX_SPEC_USER_TEMPLATE.format(
            failure_summary=summary.to_dict(),
            validation_error=validation_error[:12000],
            content=current[:24000],
        ),
    ).strip()
    if repaired and repaired != current.strip():
        write_text(file_path, repaired if repaired.endswith('\n') else repaired + '\n')
        return True
    return changed or (read_text(file_path) != before)


def run_runtime_autofix(
    provider: LLMProvider,
    framework_dir: Path,
    workspace_dir: Path,
    spec_path: Path,
    validation_error: str,
    summary: FailureSummary,
    runtime_files: Iterable[Path],
    budget: int = 10,
) -> list[str]:
    changed: list[str] = []
    files = list(runtime_files)[:budget]
    if spec_path not in files:
        files.append(spec_path)

    # deterministic first pass based on category
    if summary.category in {'module_not_found', 'collection'}:
        if _repair_spec_file(spec_path, framework_dir, provider, summary, validation_error):
            changed.append(str(spec_path))
        ext = spec_path.suffix
        fixture = _ensure_base_fixture(framework_dir, ext)
        if str(fixture) not in changed:
            changed.append(str(fixture))

    for file_path in files:
        try:
            if not file_path.exists():
                continue
            if file_path == spec_path:
                if _repair_spec_file(file_path, framework_dir, provider, summary, validation_error) and str(file_path) not in changed:
                    changed.append(str(file_path))
            elif 'pageObjects' in file_path.parts:
                if _repair_locator_file(file_path, provider, summary, validation_error, workspace_dir) and str(file_path) not in changed:
                    changed.append(str(file_path))
            elif 'pages' in file_path.parts:
                if _repair_page_file(file_path, provider, summary, validation_error, workspace_dir) and str(file_path) not in changed:
                    changed.append(str(file_path))
        except Exception:
            continue
    return changed
