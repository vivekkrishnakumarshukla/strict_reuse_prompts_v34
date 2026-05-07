from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from enterprise_rag_playwright.generation.prompt_library import JS_REPAIR_SYSTEM, JS_REPAIR_USER_TEMPLATE
from enterprise_rag_playwright.providers.base import LLMProvider
from enterprise_rag_playwright.utils.files import iter_files, read_text, write_text


def _normalize_source(text: str, file_path: Path) -> str:
    lines = text.splitlines()
    cleaned: list[str] = []
    seen_expect = False
    expect_imports = {
        "const { expect } = require('@playwright/test');",
        "import { expect, type Locator, type Page } from '@playwright/test';",
        "import { expect } from '@playwright/test';",
    }
    for line in lines:
        if line.strip() in expect_imports:
            if seen_expect:
                continue
            seen_expect = True
        cleaned.append(line.rstrip())
    normalized = "\n".join(cleaned).strip() + "\n"
    return normalized


def _node_syntax_check(file_path: Path) -> tuple[bool, str]:
    if file_path.suffix == '.ts':
        return True, 'typescript syntax check deferred to playwright/tsc'
    node = shutil.which('node')
    if not node:
        return True, 'node-not-installed; syntax check skipped'
    result = subprocess.run([node, '--check', str(file_path)], capture_output=True, text=True)
    if result.returncode == 0:
        return True, 'ok'
    return False, (result.stderr or result.stdout or 'unknown syntax error').strip()


def _repair_file(provider: LLMProvider, file_path: Path, error_message: str) -> bool:
    current = read_text(file_path)
    repaired = provider.complete_text(
        JS_REPAIR_SYSTEM,
        JS_REPAIR_USER_TEMPLATE.format(file_path=file_path, error_message=error_message, content=current),
    )
    repaired = repaired.strip()
    if not repaired:
        return False
    write_text(file_path, repaired if repaired.endswith('\n') else repaired + '\n')
    return True


def self_heal_framework(provider: LLMProvider, framework_dir: Path, output_dir: Path | None = None, max_rounds: int = 2) -> list[dict]:
    changed: list[dict] = []
    targets = [
        path
        for path in iter_files(framework_dir, extensions={'.js', '.ts'})
        if any(part in {'pages', 'pageObjects', 'tests', 'testFixtures', 'utils'} for part in path.parts)
    ]
    for file_path in targets:
        write_text(file_path, _normalize_source(read_text(file_path), file_path))
        ok, message = _node_syntax_check(file_path)
        rounds = 0
        while not ok and rounds < max_rounds:
            repaired = _repair_file(provider, file_path, message)
            rounds += 1
            if not repaired:
                break
            ok, message = _node_syntax_check(file_path)
        changed.append({
            'file_path': str(file_path),
            'status': 'ok' if ok else 'needs_review',
            'rounds': rounds,
            'message': message,
        })
    if output_dir:
        from enterprise_rag_playwright.reporting.report_writer import write_json_report
        write_json_report('self_heal_report.json', changed, output_dir)
    return changed
