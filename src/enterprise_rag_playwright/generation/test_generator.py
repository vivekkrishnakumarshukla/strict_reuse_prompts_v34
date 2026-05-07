from __future__ import annotations

import shutil
import re
from dataclasses import dataclass
from pathlib import Path

from enterprise_rag_playwright.config import Settings
from enterprise_rag_playwright.dom.crawler import load_dom_inventory
from enterprise_rag_playwright.dom.resolver import resolve_locator_candidates
from enterprise_rag_playwright.framework.analyzer import analyze_framework, write_manifest
from enterprise_rag_playwright.framework.page_catalog import page_file_for_class, page_object_file_for_class, preferred_source_extension
from enterprise_rag_playwright.framework.reuse_resolver import resolve_reusable_methods
from enterprise_rag_playwright.generation.action_parser import parse_functional_testcases
from enterprise_rag_playwright.generation.framework_preparer import prepare_framework
from enterprise_rag_playwright.generation.page_object_completer import complete_or_create_method
from enterprise_rag_playwright.indexing.vector_store import LocalVectorStore
from enterprise_rag_playwright.models.domain import GenerationDecision
from enterprise_rag_playwright.providers.base import LLMProvider
from enterprise_rag_playwright.utils.files import write_text
from enterprise_rag_playwright.validation.playwright_runner import attempt_runtime_repair, repair_generated_spec, run_playwright_validation, write_validation_report
from enterprise_rag_playwright.validation.self_heal import self_heal_framework


@dataclass
class StepPlan:
    step: object
    decision_type: str
    class_name: str
    variable_name: str
    method_name: str
    locator_key: str = ''
    explanation: str = ''


def _slugify(value: str) -> str:
    cleaned = re.sub(r'[^A-Za-z0-9]+', '_', value.strip().lower())
    cleaned = re.sub(r'_+', '_', cleaned).strip('_')
    return cleaned or 'generated_test'


def _to_var_name(class_name: str) -> str:
    return class_name[:1].lower() + class_name[1:] if class_name else 'pageObject'


def _find_existing_method(manifest, class_name: str, method_name: str):
    for method in manifest.methods:
        if method.class_name == class_name and method.method_name == method_name:
            return method
    return None


def _ensure_method_exists(manifest, class_name: str, method_name: str):
    return _find_existing_method(manifest, class_name, method_name) is not None




def _incomplete_method_match_score(step, method) -> float:
    if not method.is_incomplete:
        return -1.0
    step_terms = _keyword_set(' '.join([step.action, step.target or '', step.expected or '', step.raw_text or '', step.page_hint or '']))
    method_terms = _keyword_set(' '.join([method.method_name] + method.comments + [method.class_name]))
    score = float(len(step_terms & method_terms))
    name_norm = method.method_name.lower()
    target_norm = (step.target or step.expected or '').lower()
    if target_norm and target_norm in name_norm:
        score += 3.0
    if step.page_hint and step.page_hint.lower() in method.class_name.lower():
        score += 2.0
    action_map = {
        'click': ('click', 'tap', 'press'),
        'fill': ('enter', 'type', 'fill', 'set'),
        'select': ('select', 'choose'),
        'navigate': ('open', 'navigate', 'goto'),
        'assert_text': ('verify', 'assert', 'expect'),
        'assert_title': ('verify', 'assert', 'expect'),
        'wait': ('wait',),
        'check': ('check',),
        'uncheck': ('uncheck',),
    }
    if any(name_norm.startswith(prefix) for prefix in action_map.get(step.action, ())):
        score += 1.5
    return score


def _select_owned_incomplete_method(manifest, step, current_class: str):
    owned = []
    for method in manifest.methods:
        if not method.is_incomplete:
            continue
        score = _incomplete_method_match_score(step, method)
        if score <= 0:
            continue
        if current_class and method.class_name == current_class:
            score += 0.25
        owned.append((score, method))
    if not owned:
        return None
    owned.sort(key=lambda item: item[0], reverse=True)
    best_score, best_method = owned[0]
    return best_method if best_score >= 1.5 else None


def _can_create_new_method(page_file: Path, manifest) -> bool:
    if not page_file.exists():
        return True
    existing = [m for m in manifest.methods if Path(m.file_path) == page_file]
    return len(existing) == 0

def _keyword_set(text: str) -> set[str]:
    expanded = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', text or '')
    return {token.lower() for token in re.findall(r'[A-Za-z0-9]+', expanded) if len(token) > 2}


def _page_class_for_step(step, snapshots: list, manifest) -> str:
    class_names = [Path(page_file).stem for page_file in manifest.page_files]
    if not class_names:
        return 'AppPage'
    haystack_terms = _keyword_set(' '.join([step.page_hint or '', step.target or '', step.expected or '', step.raw_text or '']))
    best_score = -1
    best_class = class_names[0]
    for class_name in class_names:
        base_name = class_name.replace('Page', '')
        score = len(haystack_terms & _keyword_set(class_name + ' ' + base_name))
        if step.page_hint and step.page_hint.lower() in class_name.lower():
            score += 4
        for snap in snapshots:
            snapshot_text = f"{snap.title} {snap.url} {snap.route_template or ''}".lower()
            if base_name.lower() and base_name.lower() in snapshot_text:
                score += 1
        if score > best_score:
            best_score = score
            best_class = class_name
    return best_class


def _method_call(variable_name: str, method_name: str, step) -> str:
    if step.action in {'fill', 'select', 'set_date'} and step.value:
        return f"await {variable_name}.{method_name}({step.value!r});"
    if step.action == 'assert_text' and step.expected:
        return f"await {variable_name}.{method_name}({step.expected!r});"
    if step.action == 'navigate':
        return f"await {variable_name}.{method_name}(process.env.BASE_URL || '/');"
    return f"await {variable_name}.{method_name}();"


def _relative_module(from_dir: Path, target_file: Path) -> str:
    module_path = Path(shutil.os.path.relpath(target_file, start=from_dir)).as_posix()
    if not module_path.startswith('.'):
        module_path = './' + module_path
    if module_path.endswith('.js') or module_path.endswith('.ts'):
        module_path = module_path[:-3]
    return module_path


def _filtered_reuse(step, reusable, current_class: str) -> list:
    if step.page_hint:
        hinted = [item for item in reusable if step.page_hint.lower() in item.page_name.lower()]
        if hinted:
            return hinted
    # Prefer exact/strong reusable methods even when they live on a different page than the current page.
    strong = [item for item in reusable if item.score >= 0.75]
    if strong:
        return strong
    if current_class and step.action in {'fill', 'select', 'assert_text', 'assert_title', 'check', 'uncheck', 'click'}:
        same_page = [item for item in reusable if item.page_name == current_class]
        if same_page:
            return same_page
    return reusable


def _choose_class_for_step(step, current_class: str, inferred_class: str, selected_incomplete) -> str:
    if step.page_hint:
        return step.page_hint
    if selected_incomplete:
        return selected_incomplete.class_name if hasattr(selected_incomplete, 'class_name') else selected_incomplete.page_name
    if step.action == 'navigate':
        return inferred_class or current_class or 'AppPage'
    return current_class or inferred_class or 'AppPage'


def _plan_steps(provider: LLMProvider, manifest, vector_store: LocalVectorStore, steps, workspace_dir: Path):
    snapshots = load_dom_inventory(workspace_dir)
    plans: list[StepPlan] = []
    current_class = _page_class_for_step(steps[0], snapshots, manifest) if steps else 'AppPage'
    for step in steps:
        retrieval_hits = vector_store.search(provider, step.raw_text, top_k=6) if vector_store.exists() else []
        reusable = resolve_reusable_methods(step, manifest, retrieval_hits, top_k=5)
        reusable = _filtered_reuse(step, reusable, current_class)

        selected_complete = next((item for item in reusable if item.score >= 0.75 and not item.is_incomplete), None)
        if selected_complete and _ensure_method_exists(manifest, selected_complete.page_name, selected_complete.method_name):
            plans.append(StepPlan(step=step, decision_type='reuse', class_name=selected_complete.page_name, variable_name=_to_var_name(selected_complete.page_name), method_name=selected_complete.method_name, explanation=selected_complete.reason))
            current_class = selected_complete.page_name or current_class
            continue

        owned_incomplete = _select_owned_incomplete_method(manifest, step, current_class)
        inferred_class = _page_class_for_step(step, snapshots, manifest)
        class_name = _choose_class_for_step(step, current_class, inferred_class, owned_incomplete)
        page_file = page_file_for_class(Path(manifest.framework_dir), manifest, class_name)
        locator_file = page_object_file_for_class(Path(manifest.framework_dir), manifest, class_name)

        existing_method = None
        if owned_incomplete:
            existing_method = owned_incomplete
            class_name = owned_incomplete.class_name
            page_file = Path(owned_incomplete.file_path)
            locator_file = page_object_file_for_class(Path(manifest.framework_dir), manifest, class_name)

        scoped_snapshots = [snap for snap in snapshots if class_name.replace('Page', '').lower() in f"{snap.title} {snap.url} {snap.route_template or ''}".lower()]
        locator_candidates = resolve_locator_candidates(step, scoped_snapshots, top_k=8)

        allow_create_method = _can_create_new_method(page_file, manifest)
        payload = complete_or_create_method(
            provider=provider,
            step=step,
            class_name=class_name,
            page_file=page_file,
            locator_file=locator_file,
            existing_method=existing_method,
            locator_candidates=locator_candidates,
            allow_create_method=allow_create_method,
        )
        manifest = analyze_framework(Path(manifest.framework_dir))
        write_manifest(manifest, workspace_dir)

        method_name = payload['method_name']
        method_exists = _ensure_method_exists(manifest, class_name, method_name)
        if method_exists:
            plans.append(StepPlan(step=step, decision_type='patch_or_create' if existing_method else 'reuse_or_create', class_name=class_name, variable_name=_to_var_name(class_name), method_name=method_name, locator_key=payload.get('locator_key', ''), explanation=payload.get('explanation', '')))
            current_class = class_name or current_class
            continue

        # Strict exact-cardinality rule: do not invent extra methods in existing page files.
        # Leave the step unmapped if no declared method signature owns it.
        plans.append(StepPlan(step=step, decision_type='unmapped', class_name=class_name, variable_name=_to_var_name(class_name), method_name='__unmapped__', locator_key=payload.get('locator_key', ''), explanation='No declared method signature owned this step in the existing page files.'))
    return sorted(plans, key=lambda item: item.step.index)


def _copy_if_exists(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    shutil.copy2(source, target)


def generate_tests(provider: LLMProvider, framework_dir: Path, testcase_file: Path, workspace_dir: Path, output_dir: Path):
    output_dir.mkdir(parents=True, exist_ok=True)
    prepare_framework(provider, framework_dir, workspace_dir, report_dir=output_dir)
    manifest = analyze_framework(framework_dir)
    write_manifest(manifest, workspace_dir)

    vector_store = LocalVectorStore(workspace_dir / 'index')
    testcase_text = testcase_file.read_text(encoding='utf-8')
    steps = parse_functional_testcases(provider, testcase_text)
    plans = _plan_steps(provider, manifest, vector_store, steps, workspace_dir)

    required_classes: list[str] = []
    for plan in plans:
        if plan.class_name and plan.class_name not in required_classes:
            required_classes.append(plan.class_name)

    ext = preferred_source_extension(framework_dir, manifest)
    framework_tests_dir = Path(manifest.tests_dir) if manifest.tests_dir else framework_dir / 'tests'
    framework_tests_dir.mkdir(parents=True, exist_ok=True)
    tests_dir = output_dir / 'tests'
    failed_tests_dir = output_dir / 'failed_tests'
    tests_dir.mkdir(parents=True, exist_ok=True)
    failed_tests_dir.mkdir(parents=True, exist_ok=True)

    slug = _slugify(testcase_file.stem)
    candidate_spec_path = framework_tests_dir / f'{slug}.candidate.spec{ext}'
    final_framework_spec_path = framework_tests_dir / f'{slug}.spec{ext}'
    report_spec_path = tests_dir / f'{slug}.spec{ext}'
    failed_spec_path = failed_tests_dir / f'{slug}.spec{ext}'

    fixture_dir = Path(manifest.fixtures_dir) if manifest.fixtures_dir else framework_dir / 'testFixtures'
    fixture_file = fixture_dir / f'base.fixture{ext}'
    if not fixture_file.exists():
        fixture_file = fixture_dir / ('base.fixture.js' if ext == '.js' else 'base.fixture.ts')

    if ext == '.ts':
        generated_lines = [f"import {{ test, expect }} from '{_relative_module(candidate_spec_path.parent, fixture_file)}';"]
        for class_name in required_classes:
            page_file = page_file_for_class(framework_dir, manifest, class_name)
            generated_lines.append(f"import {{ {class_name} }} from '{_relative_module(candidate_spec_path.parent, page_file)}';")
    else:
        generated_lines = [f"const {{ test, expect }} = require('{_relative_module(candidate_spec_path.parent, fixture_file)}');"]
        for class_name in required_classes:
            page_file = page_file_for_class(framework_dir, manifest, class_name)
            generated_lines.append(f"const {{ {class_name} }} = require('{_relative_module(candidate_spec_path.parent, page_file)}');")
    generated_lines.extend(['', f"test('{testcase_file.stem.replace('_', ' ')}', async ({{ app }}) => {{", '  const __page = app.page || app;'])
    for class_name in required_classes:
        generated_lines.append(f"  const {_to_var_name(class_name)} = new {class_name}(__page);")
    generated_lines.append('')

    decisions = []
    for plan in plans:
        step = plan.step
        generated_lines.append(f"  // Step {step.index}: {step.raw_text}")
        if plan.decision_type == 'unmapped' or plan.method_name == '__unmapped__':
            code_line = f"  // UNMAPPED: {step.raw_text}"
            generated_lines.append(code_line)
            decisions.append(GenerationDecision(step=step, decision_type=plan.decision_type, page_name=plan.class_name, method_name='', locator_key=plan.locator_key, code_line=code_line.strip(), explanation=plan.explanation, is_unmapped=True))
            generated_lines.append('')
            continue
        code_line = '  ' + _method_call(plan.variable_name, plan.method_name, step)
        generated_lines.append(code_line)
        decisions.append(GenerationDecision(step=step, decision_type=plan.decision_type, page_name=plan.class_name, method_name=plan.method_name, locator_key=plan.locator_key, code_line=code_line.strip(), explanation=plan.explanation, is_unmapped=False))
        generated_lines.append('')

    generated_lines.extend(['});', ''])
    write_text(candidate_spec_path, '\n'.join(generated_lines))

    self_heal_framework(provider, framework_dir, output_dir=output_dir)
    self_heal_framework(provider, output_dir, output_dir=output_dir)

    settings = Settings.from_env()
    validation_history = []
    validation = run_playwright_validation(candidate_spec_path, framework_dir, timeout_seconds=settings.validation_timeout_seconds)
    validation_history.append(validation)
    rounds = 0
    stalled_rounds = 0
    previous_signature = ''
    while validation.get('status') == 'failed' and rounds < settings.max_validation_repair_rounds:
        error_message = '\n'.join(part for part in [validation.get('stderr', ''), validation.get('stdout', '')] if part).strip() or 'Playwright runtime validation failed'
        category = (validation.get('failure_summary') or {}).get('category', 'unknown')
        if category in {'module_not_found', 'collection', 'syntax', 'page_binding'}:
            repair_generated_spec(provider, candidate_spec_path, error_message)
        elif rounds == 0:
            repair_generated_spec(provider, candidate_spec_path, error_message)
        repair_payload = attempt_runtime_repair(provider, framework_dir, workspace_dir, candidate_spec_path, error_message, max_files=settings.runtime_autofix_budget)
        self_heal_framework(provider, framework_dir, output_dir=output_dir)
        validation = run_playwright_validation(candidate_spec_path, framework_dir, timeout_seconds=settings.validation_timeout_seconds)
        validation['runtime_repaired_files'] = repair_payload.get('changed_files', [])
        validation['autofix_failure_summary'] = repair_payload.get('failure_summary', {})
        validation_history.append(validation)
        signature = str((validation.get('failure_summary') or {}).get('category')) + '|' + (validation.get('stderr') or '')[:500]
        if signature == previous_signature and not repair_payload.get('changed_files'):
            stalled_rounds += 1
        else:
            stalled_rounds = 0
        previous_signature = signature
        rounds += 1
        if stalled_rounds >= 2:
            break

    final_status = validation.get('status', 'skipped')
    for path in (final_framework_spec_path, report_spec_path, failed_spec_path):
        if path.exists():
            path.unlink()

    if final_status == 'passed':
        candidate_spec_path.replace(final_framework_spec_path)
        _copy_if_exists(final_framework_spec_path, report_spec_path)
        final_artifact_path = report_spec_path
    else:
        candidate_spec_path.replace(failed_spec_path)
        final_artifact_path = failed_spec_path

    write_validation_report(output_dir, {
        'attempts': validation_history,
        'final_status': final_status,
        'framework_spec_path': str(final_framework_spec_path if final_status == 'passed' else candidate_spec_path),
        'final_spec_path': str(final_artifact_path),
        'promoted_to_tests': final_status == 'passed',
        'repair_rounds_used': rounds,
        'note': 'Step order is preserved from the functional testcase source. Existing finalized methods and locators are reused and not rewritten.',
    })
    return final_artifact_path, decisions
