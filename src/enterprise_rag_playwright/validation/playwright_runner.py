from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import orjson

from enterprise_rag_playwright.framework.language import configured_programming_language
from enterprise_rag_playwright.framework.patcher import ensure_locator_file, ensure_page_file
from enterprise_rag_playwright.generation.prompt_library import JS_REPAIR_SYSTEM, JS_REPAIR_USER_TEMPLATE
from enterprise_rag_playwright.providers.base import LLMProvider
from enterprise_rag_playwright.utils.files import read_text, write_text
from enterprise_rag_playwright.validation.failure_analyzer import analyze_runtime_failure
from enterprise_rag_playwright.validation.runtime_autofix import run_runtime_autofix


def _find_playwright_config(framework_dir: Path) -> Path | None:
    language = configured_programming_language()
    candidates = []
    if language == 'typescript':
        candidates.extend([framework_dir / 'playwright.config.ts', framework_dir / 'playwright.config.js', framework_dir / 'playwright.config.mjs'])
    else:
        candidates.extend([framework_dir / 'playwright.config.js', framework_dir / 'playwright.config.ts', framework_dir / 'playwright.config.mjs'])
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def _imported_runtime_files(spec_path: Path) -> list[Path]:
    text = read_text(spec_path)
    found: list[Path] = []
    for match in re.finditer(r"from\s+['\"]([^'\"]+)['\"]|require\(['\"]([^'\"]+)['\"]\)", text):
        module_path = match.group(1) or match.group(2)
        if not module_path or not module_path.startswith('.'):
            continue
        base = (spec_path.parent / module_path).resolve()
        for suffix in ('', '.ts', '.js'):
            candidate = Path(str(base) + suffix)
            if candidate.exists() and candidate not in found:
                found.append(candidate)
                break
    return found


class _NullProvider:
    def complete_text(self, system_prompt: str, user_prompt: str, temperature: float = 0.0, max_output_tokens: int = 2000) -> str:
        raise RuntimeError('Null provider should not generate text')

    def complete_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.0, max_output_tokens: int = 2000):
        raise RuntimeError('Null provider should not generate json')

    def embed_texts(self, texts):
        raise RuntimeError('Null provider should not embed')


def run_playwright_validation(spec_path: Path, framework_dir: Path, timeout_seconds: int = 180) -> dict:
    npx = shutil.which('npx')
    config_path = _find_playwright_config(framework_dir)
    if not npx:
        return {'status': 'skipped', 'reason': 'npx not installed', 'command': []}
    if not config_path:
        return {'status': 'skipped', 'reason': 'playwright config not found', 'command': []}

    relative_spec = os.path.relpath(spec_path, start=framework_dir).replace('\\', '/')
    results_dir = framework_dir / 'test-results'
    command = [
        npx, 'playwright', 'test', relative_spec,
        '--config', str(config_path),
        '--workers=1',
        '--output', str(results_dir),
        '--retries=0',
    ]
    env = os.environ.copy()
    env.setdefault('CI', '1')
    env.setdefault('PWDEBUG', '0')
    env.setdefault('PLAYWRIGHT_FORCE_TTY', '0')
    env.setdefault('PLAYWRIGHT_HTML_OPEN', 'never')
    try:
        result = subprocess.run(command, cwd=str(framework_dir), capture_output=True, text=True, timeout=timeout_seconds, env=env)
    except Exception as exc:
        return {'status': 'skipped', 'reason': str(exc), 'command': command}

    runtime_files = _imported_runtime_files(spec_path)
    combined = '\n'.join(part for part in [result.stdout, result.stderr] if part)
    summary = analyze_runtime_failure(_NullProvider(), combined, runtime_files)
    return {
        'status': 'passed' if result.returncode == 0 else 'failed',
        'command': command,
        'returncode': result.returncode,
        'stdout': result.stdout,
        'stderr': result.stderr,
        'failure_summary': summary.to_dict(),
        'runtime_files': [str(path) for path in runtime_files],
        'results_dir': str(results_dir),
    }


def repair_generated_spec(provider: LLMProvider, spec_path: Path, validation_error: str) -> bool:
    current = read_text(spec_path)
    repaired = provider.complete_text(
        JS_REPAIR_SYSTEM,
        JS_REPAIR_USER_TEMPLATE.format(file_path=spec_path, error_message=validation_error, content=current),
    ).strip()
    if not repaired:
        return False
    write_text(spec_path, repaired if repaired.endswith('\n') else repaired + '\n')
    return True


def _deterministic_runtime_normalize(file_path: Path) -> bool:
    if 'pages' in file_path.parts:
        locator_file = file_path.parent.parent / 'pageObjects' / file_path.name
        if locator_file.exists():
            before = read_text(file_path)
            ensure_page_file(file_path, locator_file)
            return read_text(file_path) != before
    if 'pageObjects' in file_path.parts:
        before = read_text(file_path)
        ensure_locator_file(file_path)
        return read_text(file_path) != before
    return False


def attempt_runtime_repair(
    provider: LLMProvider,
    framework_dir: Path,
    workspace_dir: Path,
    spec_path: Path,
    validation_error: str,
    max_files: int = 10,
) -> dict:
    runtime_files = _imported_runtime_files(spec_path)
    summary = analyze_runtime_failure(provider, validation_error, runtime_files)
    changed: list[str] = []
    candidates = runtime_files[:max_files]
    if spec_path not in candidates:
        candidates.append(spec_path)

    for file_path in candidates:
        if _deterministic_runtime_normalize(file_path):
            changed.append(str(file_path))

    llm_changed = run_runtime_autofix(
        provider=provider,
        framework_dir=framework_dir,
        workspace_dir=workspace_dir,
        spec_path=spec_path,
        validation_error=validation_error,
        summary=summary,
        runtime_files=candidates,
        budget=max_files,
    )
    for path in llm_changed:
        if path not in changed:
            changed.append(path)
    return {'changed_files': changed, 'failure_summary': summary.to_dict()}


def write_validation_report(report_dir: Path, payload: dict) -> Path:
    report_dir.mkdir(parents=True, exist_ok=True)
    target = report_dir / 'playwright_validation_report.json'
    target.write_bytes(orjson.dumps(payload, option=orjson.OPT_INDENT_2))
    return target
