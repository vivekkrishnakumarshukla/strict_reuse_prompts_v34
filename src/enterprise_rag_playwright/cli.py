from __future__ import annotations

import asyncio
from pathlib import Path

import typer
from rich import print as rprint

from enterprise_rag_playwright.config import Settings
from enterprise_rag_playwright.dom.auth_bootstrap import bootstrap_auth_state, write_auth_report, load_auth_metadata
from enterprise_rag_playwright.dom.codegen import launch_codegen
from enterprise_rag_playwright.dom.codegen_merge import merge_codegen_file
from enterprise_rag_playwright.validation.self_heal import self_heal_framework
from enterprise_rag_playwright.dom.crawler import crawl_same_origin, save_dom_inventory
from enterprise_rag_playwright.dom.agent import autonomous_explore_application, save_agent_capture_report
from enterprise_rag_playwright.dom.guided_capture import start_guided_capture_session
from enterprise_rag_playwright.dom.capture_catalog import save_captured_locators
from enterprise_rag_playwright.dom.discovery import load_click_plan, load_seed_urls
from enterprise_rag_playwright.framework.analyzer import analyze_framework, write_manifest
from enterprise_rag_playwright.framework.bootstrap import bootstrap_playwright_framework
from enterprise_rag_playwright.generation.framework_preparer import prepare_framework
from enterprise_rag_playwright.generation.catalog_materializer import materialize_pageobjects_from_catalog
from enterprise_rag_playwright.generation.test_generator import generate_tests
from enterprise_rag_playwright.generation.traceability import write_traceability
from enterprise_rag_playwright.indexing.chunker import build_chunks
from enterprise_rag_playwright.indexing.embeddings import embed_chunks
from enterprise_rag_playwright.indexing.scanner import scan_framework_files
from enterprise_rag_playwright.indexing.vector_store import LocalVectorStore
from enterprise_rag_playwright.logging_utils import configure_logging
from enterprise_rag_playwright.providers.factory import build_provider
from enterprise_rag_playwright.reporting.coverage import summarize_coverage
from enterprise_rag_playwright.reporting.locator_report import write_locator_reports
from enterprise_rag_playwright.reporting.report_writer import write_json_report, write_unmapped_report

app = typer.Typer(add_completion=False, help='Enterprise Playwright RAG CLI')


@app.callback()
def main() -> None:
    settings = Settings.from_env()
    configure_logging(settings.log_level)


@app.command('index-framework')
def index_framework(
    framework_dir: Path = typer.Option(..., exists=True, file_okay=False, dir_okay=True),
    workspace: Path = typer.Option(Path('workspace')),
) -> None:
    settings = Settings.from_env()
    settings.workspace_dir = workspace.resolve()
    settings.ensure_workspace()

    provider = build_provider(settings)
    scanned = scan_framework_files(framework_dir)
    chunks = build_chunks(framework_dir, scanned, settings.max_chunk_tokens, settings.chunk_overlap_tokens)
    embeddings = embed_chunks(provider, chunks)
    store = LocalVectorStore(settings.workspace_dir / 'index')
    store.save(chunks, embeddings)

    manifest = analyze_framework(framework_dir)
    write_manifest(manifest, settings.workspace_dir)
    rprint(f"[green]Indexed[/green] {len(scanned)} files and {len(chunks)} chunks into {settings.workspace_dir}")


@app.command('bootstrap-auth')
def bootstrap_auth(
    base_url: str = typer.Option(...),
    workspace: Path = typer.Option(Path('workspace')),
) -> None:
    settings = Settings.from_env()
    settings.workspace_dir = workspace.resolve()
    settings.ensure_workspace()
    auth_state_path = asyncio.run(bootstrap_auth_state(settings, base_url=base_url))
    meta = load_auth_metadata(auth_state_path)
    report = write_auth_report(settings.workspace_dir / 'runs', {
        'status': 'passed',
        'base_url': base_url,
        'storage_state': str(auth_state_path),
        'auth_login_url': settings.auth_login_url or base_url,
        'auth_post_login_url': settings.auth_post_login_url,
        'final_url': meta.get('final_url', ''),
    })
    rprint(f"[green]Bootstrapped auth state[/green] -> {auth_state_path}")
    rprint(f"[green]Auth report[/green] -> {report}")


@app.command('scan-dom')
def scan_dom(
    base_url: str = typer.Option(...),
    workspace: Path = typer.Option(Path('workspace')),
    storage_state: str | None = typer.Option(None),
    seed_file: Path | None = typer.Option(None),
    click_plan_file: Path | None = typer.Option(None),
) -> None:
    settings = Settings.from_env()
    settings.workspace_dir = workspace.resolve()
    settings.ensure_workspace()

    resolved_storage_state = storage_state
    auth_payload: dict | None = None
    if not resolved_storage_state and settings.auth_enabled and settings.auth_bootstrap_on_scan:
        auth_state_path = asyncio.run(bootstrap_auth_state(settings, base_url=base_url, timeout_ms=settings.dom_navigation_timeout_ms))
        resolved_storage_state = str(auth_state_path)
        auth_payload = {
            'status': 'passed',
            'base_url': base_url,
            'storage_state': resolved_storage_state,
            'auth_login_url': settings.auth_login_url or base_url,
            'auth_post_login_url': settings.auth_post_login_url,
            'mode': 'scan-dom auto bootstrap',
        }
        write_auth_report(settings.workspace_dir / 'runs', auth_payload)

    seed_urls = load_seed_urls(seed_file, base_url, env_urls=settings.crawl_seed_urls)
    if resolved_storage_state:
        try:
            meta = load_auth_metadata(Path(resolved_storage_state))
            final_url = str(meta.get('final_url', '')).strip()
            if final_url:
                seed_urls.insert(0, final_url)
        except Exception:
            pass
    if settings.auth_post_login_url:
        from urllib.parse import urljoin
        seed_urls.insert(0, urljoin(base_url, settings.auth_post_login_url))
    click_plan = load_click_plan(click_plan_file) if click_plan_file else []
    snapshots = asyncio.run(
        crawl_same_origin(
            base_url=base_url,
            storage_state=resolved_storage_state,
            max_pages=settings.dom_max_pages,
            max_elements_per_page=settings.dom_max_elements_per_page,
            timeout_ms=settings.dom_navigation_timeout_ms,
            seed_urls=seed_urls,
            click_plan=click_plan,
            dynamic_route_hints=settings.crawl_dynamic_route_hints,
            nav_keywords=settings.crawl_nav_keywords,
        )
    )
    agent_captures: list[dict] = []
    if settings.agent_enabled:
        initial_urls = []
        if snapshots:
            initial_urls.extend([snap.url for snap in snapshots[: min(5, len(snapshots))]])
        else:
            initial_urls.append(base_url)
        if seed_urls:
            initial_urls.extend(seed_urls)
        agent_snapshots, agent_captures = asyncio.run(
            autonomous_explore_application(
                base_url=base_url,
                storage_state=resolved_storage_state,
                initial_urls=list(dict.fromkeys(initial_urls)),
                max_pages=settings.dom_max_pages,
                max_depth=settings.agent_max_depth,
                max_actions_per_page=settings.agent_max_actions_per_page,
                revisit_template_limit=settings.agent_revisit_template_limit,
                max_elements_per_page=settings.dom_max_elements_per_page,
                timeout_ms=settings.dom_navigation_timeout_ms,
                click_plan=click_plan,
                dynamic_route_hints=settings.crawl_dynamic_route_hints,
                nav_keywords=settings.crawl_nav_keywords,
            )
        )
        seen_urls = {snap.url for snap in snapshots}
        seen_templates = {(snap.route_template or '') for snap in snapshots}
        for snap in agent_snapshots:
            template = snap.route_template or ''
            if snap.url in seen_urls and template in seen_templates:
                continue
            snapshots.append(snap)
            seen_urls.add(snap.url)
            if template:
                seen_templates.add(template)
    target = save_dom_inventory(snapshots, settings.workspace_dir)
    json_path, yaml_path, md_path = write_locator_reports(snapshots, settings.workspace_dir / 'dom')
    capture_report = None
    if agent_captures:
        capture_report = save_agent_capture_report(agent_captures, settings.workspace_dir)
    rprint(f"[green]Saved DOM inventory[/green] with {len(snapshots)} pages -> {target}")
    rprint(f"[green]Locator reports[/green] -> {json_path}, {yaml_path}, {md_path}")
    if capture_report:
        rprint(f"[green]Agent capture report[/green] -> {capture_report}")
    if auth_payload:
        rprint(f"[green]Auth bootstrap[/green] -> {auth_payload['storage_state']}")


@app.command('prepare-framework')
def prepare_framework_cli(
    framework_dir: Path = typer.Option(..., exists=True, file_okay=False, dir_okay=True),
    workspace: Path = typer.Option(Path('workspace')),
    output_dir: Path = typer.Option(Path('output/generated')),
) -> None:
    settings = Settings.from_env()
    settings.workspace_dir = workspace.resolve()
    settings.ensure_workspace()
    provider = build_provider(settings)
    manifest_path, decisions = prepare_framework(provider=provider, framework_dir=framework_dir.resolve(), workspace_dir=settings.workspace_dir, report_dir=output_dir.resolve())
    rprint(f"[green]Prepared framework[/green] -> {manifest_path}")
    rprint(f"[green]Framework decisions[/green] {len(decisions)}")


@app.command('generate-tests')
def generate_cli(
    framework_dir: Path = typer.Option(..., exists=True, file_okay=False, dir_okay=True),
    testcase_file: Path = typer.Option(..., exists=True, file_okay=True, dir_okay=False),
    workspace: Path = typer.Option(Path('workspace')),
    output_dir: Path = typer.Option(Path('output/generated')),
) -> None:
    settings = Settings.from_env()
    settings.workspace_dir = workspace.resolve()
    settings.ensure_workspace()
    provider = build_provider(settings)

    spec_path, decisions = generate_tests(provider=provider, framework_dir=framework_dir.resolve(), testcase_file=testcase_file.resolve(), workspace_dir=settings.workspace_dir, output_dir=output_dir.resolve())

    traceability = write_traceability(decisions, output_dir.resolve())
    coverage_payload = summarize_coverage(decisions)
    coverage_path = write_json_report('coverage_summary.json', coverage_payload, output_dir.resolve())
    unmapped_path = write_unmapped_report(decisions, output_dir.resolve())

    validation_report = output_dir.resolve() / 'playwright_validation_report.json'
    if validation_report.exists():
        import orjson
        payload = orjson.loads(validation_report.read_bytes())
        if payload.get('final_status') == 'failed':
            attempts = payload.get('attempts', [])
            last = attempts[-1] if attempts else {}
            summary = last.get('failure_summary') or last.get('autofix_failure_summary') or {}
            reason = summary.get('actionable_hint') or summary.get('summary') or (last.get('stderr') or last.get('stdout') or 'Validation failed')[:500]
            rprint(f"[red]Validation failed[/red] -> {reason}")

    rprint(f"[green]Generated test[/green] -> {spec_path}")
    rprint(f"[green]Traceability[/green] -> {traceability}")
    rprint(f"[green]Coverage[/green] -> {coverage_path}")
    rprint(f"[green]Unmapped[/green] -> {unmapped_path}")


@app.command('codegen-launch')
def codegen_launch(url: str = typer.Option(...), storage_state: str | None = typer.Option(None)) -> None:
    raise SystemExit(launch_codegen(url, storage_state=storage_state))


@app.command('merge-codegen')
def merge_codegen(
    recorded_file: Path = typer.Option(..., exists=True, dir_okay=False),
    page_file: Path = typer.Option(..., exists=True, dir_okay=False),
    locator_file: Path = typer.Option(..., exists=True, dir_okay=False),
    method_name: str = typer.Option('playwrightCodegenFlow'),
) -> None:
    merge_codegen_file(recorded_file=recorded_file, page_file=page_file, locator_file=locator_file, method_name=method_name)
    rprint(f"[green]Merged recorded actions[/green] into {page_file} with locators in {locator_file}")


@app.command('self-heal')
def self_heal_command(
    framework_dir: Path = typer.Option(..., exists=True, file_okay=False, dir_okay=True),
    workspace: Path = typer.Option(Path('workspace')),
    output_dir: Path = typer.Option(Path('output/generated')),
) -> None:
    settings = Settings.from_env()
    settings.workspace_dir = workspace.resolve()
    settings.ensure_workspace()
    provider = build_provider(settings)
    report = self_heal_framework(provider, framework_dir.resolve(), output_dir=output_dir.resolve())
    rprint(f"[green]Self-heal complete[/green] -> {len(report)} files checked")


@app.command('bootstrap-framework')
def bootstrap_framework_cli(
    framework_dir: Path = typer.Option(..., file_okay=False, dir_okay=True),
) -> None:
    settings = Settings.from_env()
    payload = bootstrap_playwright_framework(framework_dir.resolve(), settings.programming_language)
    rprint(f"[green]Bootstrapped framework[/green] -> {payload['framework_dir']} ({payload['programming_language']}, {payload['extension']})")




@app.command('start-guided-capture')
def start_guided_capture(
    base_url: str = typer.Option(...),
    workspace: Path = typer.Option(Path('workspace')),
    storage_state: str | None = typer.Option(None),
    headless: bool = typer.Option(False),
) -> None:
    settings = Settings.from_env()
    settings.workspace_dir = workspace.resolve()
    settings.ensure_workspace()
    session_path = settings.guided_capture_session_path
    if not session_path.is_absolute():
        session_path = Path.cwd() / session_path
    resolved_storage_state = storage_state
    if not resolved_storage_state and settings.auth_enabled and settings.auth_bootstrap_on_scan:
        auth_state_path = asyncio.run(bootstrap_auth_state(settings, base_url=base_url, timeout_ms=settings.dom_navigation_timeout_ms))
        resolved_storage_state = str(auth_state_path)
    target = asyncio.run(start_guided_capture_session(base_url=base_url, session_path=session_path, storage_state=resolved_storage_state, headless=headless, timeout_ms=settings.dom_navigation_timeout_ms))
    rprint(f"[green]Guided capture session saved[/green] -> {target}")


@app.command('save-captured-locators')
def save_captured_locators_cli(
    workspace: Path = typer.Option(Path('workspace')),
    session_file: Path | None = typer.Option(None),
    output_file: Path | None = typer.Option(None),
) -> None:
    settings = Settings.from_env()
    settings.workspace_dir = workspace.resolve()
    settings.ensure_workspace()
    session_path = session_file.resolve() if session_file else (settings.guided_capture_session_path if settings.guided_capture_session_path.is_absolute() else Path.cwd() / settings.guided_capture_session_path)
    catalog_path = output_file.resolve() if output_file else (settings.guided_capture_catalog_path if settings.guided_capture_catalog_path.is_absolute() else Path.cwd() / settings.guided_capture_catalog_path)
    target = save_captured_locators(session_path, catalog_path)
    rprint(f"[green]Guided capture catalog saved[/green] -> {target}")


@app.command('materialize-pageobjects')
def materialize_pageobjects_cli(
    framework_dir: Path = typer.Option(..., exists=True, file_okay=False, dir_okay=True),
    workspace: Path = typer.Option(Path('workspace')),
    catalog_file: Path | None = typer.Option(None),
    output_dir: Path = typer.Option(Path('output/generated')),
) -> None:
    settings = Settings.from_env()
    settings.workspace_dir = workspace.resolve()
    settings.ensure_workspace()
    catalog_path = catalog_file.resolve() if catalog_file else (settings.guided_capture_catalog_path if settings.guided_capture_catalog_path.is_absolute() else Path.cwd() / settings.guided_capture_catalog_path)
    report_path, decisions = materialize_pageobjects_from_catalog(framework_dir.resolve(), catalog_path, report_dir=output_dir.resolve())
    rprint(f"[green]Materialized pageObjects from catalog[/green] -> {report_path}")
    rprint(f"[green]Decisions[/green] {len(decisions)}")


@app.command('generate-tests-from-catalog')
def generate_tests_from_catalog(
    framework_dir: Path = typer.Option(..., exists=True, file_okay=False, dir_okay=True),
    testcase_file: Path = typer.Option(..., exists=True, file_okay=True, dir_okay=False),
    workspace: Path = typer.Option(Path('workspace')),
    catalog_file: Path | None = typer.Option(None),
    output_dir: Path = typer.Option(Path('output/generated')),
) -> None:
    settings = Settings.from_env()
    settings.workspace_dir = workspace.resolve()
    settings.ensure_workspace()
    catalog_path = catalog_file.resolve() if catalog_file else (settings.guided_capture_catalog_path if settings.guided_capture_catalog_path.is_absolute() else Path.cwd() / settings.guided_capture_catalog_path)
    materialize_pageobjects_from_catalog(framework_dir.resolve(), catalog_path, report_dir=output_dir.resolve())
    provider = build_provider(settings)
    spec_path, decisions = generate_tests(provider=provider, framework_dir=framework_dir.resolve(), testcase_file=testcase_file.resolve(), workspace_dir=settings.workspace_dir, output_dir=output_dir.resolve())
    traceability = write_traceability(decisions, output_dir.resolve())
    coverage_payload = summarize_coverage(decisions)
    coverage_path = write_json_report('coverage_summary.json', coverage_payload, output_dir.resolve())
    unmapped_path = write_unmapped_report(decisions, output_dir.resolve())
    rprint(f"[green]Generated test from catalog[/green] -> {spec_path}")
    rprint(f"[green]Traceability[/green] -> {traceability}")
    rprint(f"[green]Coverage[/green] -> {coverage_path}")
    rprint(f"[green]Unmapped[/green] -> {unmapped_path}")


@app.command('validate-generated')
def validate_generated(
    framework_dir: Path = typer.Option(..., exists=True, file_okay=False, dir_okay=True),
    spec_file: Path = typer.Option(..., exists=True, file_okay=True, dir_okay=False),
    workspace: Path = typer.Option(Path('workspace')),
    output_dir: Path = typer.Option(Path('output/generated')),
) -> None:
    settings = Settings.from_env()
    settings.workspace_dir = workspace.resolve()
    settings.ensure_workspace()
    provider = build_provider(settings)
    from enterprise_rag_playwright.validation.playwright_runner import run_playwright_validation, attempt_runtime_repair, write_validation_report
    validation = run_playwright_validation(spec_file.resolve(), framework_dir.resolve(), timeout_seconds=settings.validation_timeout_seconds)
    attempts = [validation]
    rounds = 0
    while validation.get('status') == 'failed' and rounds < settings.max_validation_repair_rounds:
        error_message = "\n".join(part for part in [validation.get('stderr', ''), validation.get('stdout', '')] if part).strip()
        repair_payload = attempt_runtime_repair(provider, framework_dir.resolve(), settings.workspace_dir, spec_file.resolve(), error_message or 'Playwright runtime validation failed', max_files=settings.runtime_autofix_budget)
        validation = run_playwright_validation(spec_file.resolve(), framework_dir.resolve(), timeout_seconds=settings.validation_timeout_seconds)
        validation['runtime_repaired_files'] = repair_payload.get('changed_files', [])
        validation['autofix_failure_summary'] = repair_payload.get('failure_summary', {})
        attempts.append(validation)
        rounds += 1
    report = write_validation_report(output_dir.resolve(), {
        'attempts': attempts,
        'final_status': validation.get('status', 'skipped'),
        'final_spec_path': str(spec_file.resolve()),
        'promoted_to_tests': validation.get('status') == 'passed',
        'repair_rounds_used': rounds,
        'note': 'validate-generated reruns the enterprise Playwright autofix loop against an existing spec file.'
    })
    rprint(f"[green]Validation report[/green] -> {report}")


if __name__ == '__main__':
    app()
