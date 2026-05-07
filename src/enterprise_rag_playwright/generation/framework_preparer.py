from __future__ import annotations

import re
from pathlib import Path

import orjson

from enterprise_rag_playwright.dom.crawler import load_dom_inventory
from enterprise_rag_playwright.dom.resolver import resolve_locator_candidates
from enterprise_rag_playwright.framework.analyzer import analyze_framework, write_manifest
from enterprise_rag_playwright.framework.page_catalog import existing_page_classes, page_object_file_for_class
from enterprise_rag_playwright.framework.patcher import ensure_locator_file, ensure_page_file, upsert_locator
from enterprise_rag_playwright.framework.parser import parse_locator_definitions, parse_locator_prompts
from enterprise_rag_playwright.generation.page_catalog_builder import materialize_page_catalogs
from enterprise_rag_playwright.generation.catalog_materializer import materialize_pageobjects_from_catalog
from enterprise_rag_playwright.generation.page_object_completer import complete_or_create_method, _best_existing_locator_key, _descriptor_from_candidate, _heuristic_locator_definition
from enterprise_rag_playwright.generation.page_object_scaffolder import scaffold_page_objects
from enterprise_rag_playwright.models.domain import PageMethod, StepAction
from enterprise_rag_playwright.providers.base import LLMProvider
from enterprise_rag_playwright.utils.files import read_text
from enterprise_rag_playwright.validation.self_heal import self_heal_framework


def _humanize(name: str) -> str:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    text = re.sub(r"[_\-]+", " ", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def _guess_action(method: PageMethod, hint_text: str) -> str:
    name = method.method_name.lower()
    text = hint_text.lower()
    if name.startswith(("open", "navigate", "goto")) or "pass the url" in text:
        return "navigate"
    if name.startswith(("click", "tap", "press")):
        return "click"
    if name.startswith(("enter", "type", "fill", "set")):
        if 'date' in name or 'calendar' in name or 'dob' in name:
            return 'set_date'
        return "fill"
    if name.startswith(("select", "choose")):
        return "select"
    if name.startswith(("verify", "assert", "expect")):
        return "assert_text"
    if name.startswith("wait"):
        return "wait"
    return "unknown"


def _guess_target(method: PageMethod, class_name: str, hint_text: str) -> str:
    text = hint_text.strip() or _humanize(method.method_name)
    name_text = _humanize(method.method_name)
    for prefix in [
        "click ", "enter ", "type ", "fill ", "select ", "choose ",
        "verify ", "assert ", "open ", "navigate ", "goto ", "wait for ",
    ]:
        if name_text.startswith(prefix):
            name_text = name_text[len(prefix):]
            break
    combined = (text + " " + name_text).strip()
    base = combined or name_text or class_name.replace("Page", "")
    base = re.sub(r"\b(?:async|method|locator|add|write|the|of|to|for|verify|click|enter|fill|select|open|page)\b", " ", base, flags=re.IGNORECASE)
    base = re.sub(r"\s+", " ", base).strip()
    return base or class_name.replace("Page", "")


def _infer_step_from_method(method: PageMethod) -> StepAction:
    comment_text = " ".join(method.comments)
    action = _guess_action(method, comment_text)
    class_hint = method.class_name.replace("Page", "")
    target = _guess_target(method, method.class_name, comment_text)
    expected = target if action == "assert_text" else ""
    raw_text = comment_text.strip() or _humanize(method.method_name)
    return StepAction(index=0, raw_text=raw_text, action=action, target=target, value="", expected=expected, page_hint=class_hint, data_key="")


def _required_classes(manifest) -> list[str]:
    return existing_page_classes(manifest)


def _locator_coverage_audit(framework_dir: Path, manifest, decisions: list[dict]) -> list[dict]:
    locator_by_page: dict[str, int] = {}
    for item in manifest.locators:
        locator_by_page[Path(item.file_path).stem] = locator_by_page.get(Path(item.file_path).stem, 0) + 1
    audit: list[dict] = []
    for class_name in _required_classes(manifest):
        locator_file = page_object_file_for_class(framework_dir, manifest, class_name)
        count = locator_by_page.get(class_name, 0)
        audit.append({
            "page_class": class_name,
            "locator_file": str(locator_file),
            "locator_count": count,
            "status": "ok" if count else "missing_locators",
            "note": "" if count else "No locators materialized for this page. Re-run scan-dom with broader crawl or merge a codegen walkthrough.",
        })
    decisions.extend({**item, "decision_type": "locator_audit"} for item in audit)
    return audit


def _page_comment_prompts(locator_file: Path) -> list[str]:
    text = read_text(locator_file)
    prompts: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("//"):
            continue
        prompt = stripped.lstrip("/").strip()
        if not prompt:
            continue
        if any(token in prompt.lower() for token in ["locator", "input", "button", "dropdown", "field", "checkbox", "title", "text", "link"]):
            prompts.append(prompt)
    return prompts




def _page_snapshot_match_score(class_name: str, snapshot) -> int:
    base_name = class_name.replace('Page', '').lower()
    hay = f"{snapshot.title} {snapshot.url} {snapshot.route_template or ''}".lower()
    score = 0
    if base_name and base_name in hay:
        score += 4
    path_parts = [part for part in re.split(r'[/\-]', snapshot.url.lower()) if part]
    if base_name in path_parts:
        score += 4
    if snapshot.route_template and base_name in snapshot.route_template.lower():
        score += 3
    return score


def _owned_snapshots(class_name: str, snapshots: list):
    scored = [(snap, _page_snapshot_match_score(class_name, snap)) for snap in snapshots]
    owned = [snap for snap, score in scored if score > 0]
    return owned

def _step_from_locator_prompt(prompt: str, class_name: str) -> StepAction:
    lower = prompt.lower()
    if any(term in lower for term in ["date", "datepicker", "calendar", "dob", "birth date"]):
        action = 'set_date'
    elif any(term in lower for term in ["input", "textbox", "field", "username", "password", "email", "name"]):
        action = "fill"
    elif any(term in lower for term in ["dropdown", "select", "combobox", "option"]):
        action = "select"
    elif any(term in lower for term in ["title", "message", "text", "label"]):
        action = "assert_text"
    elif any(term in lower for term in ["checkbox", "agree", "accept"]):
        action = "check"
    else:
        action = "click"
    target = re.sub(r"^(generate and store )?locator\s*(for|of)?\s*", "", prompt, flags=re.IGNORECASE).strip()
    target = re.sub(r"^the\s+", "", target, flags=re.IGNORECASE)
    return StepAction(index=0, raw_text=prompt, action=action, target=target, value="", expected=target if action == "assert_text" else "", page_hint=class_name.replace("Page", ""), data_key="")


def _prompt_locator_key(step: StepAction) -> str:
    text = step.target or step.raw_text
    text = re.sub(r"^(generate and store )?locator\s*(for|of)?\s*", "", text, flags=re.IGNORECASE)
    tokens = re.findall(r"[A-Za-z0-9]+", text)
    if not tokens:
        return "generatedLocator"
    head, *tail = tokens[:6]
    base = head[:1].lower() + head[1:] + "".join(token[:1].upper() + token[1:] for token in tail)
    lowered = text.lower()
    if any(term in lowered for term in ["button", "submit", "review", "next"]):
        suffix = "Button"
    elif any(term in lowered for term in ["dropdown", "select", "combobox"]):
        suffix = "Select"
    elif any(term in lowered for term in ["checkbox", "agree", "accept"]):
        suffix = "Checkbox"
    elif any(term in lowered for term in ["title", "message", "text", "label"]):
        suffix = "Text"
    else:
        suffix = "Input"
    return base + suffix


def _definition_from_candidates(candidates, step: StepAction) -> str:
    if candidates:
        return _descriptor_from_candidate(candidates[0], step)
    return _heuristic_locator_definition(step)


def _complete_locator_prompts(manifest, snapshots) -> list[dict]:
    decisions: list[dict] = []
    for locator_file_path in manifest.page_object_files:
        locator_file = Path(locator_file_path)
        class_name = locator_file.stem
        prompt_specs = _page_comment_prompts(locator_file)
        if not prompt_specs:
            continue
        existing_defs = {item.key: item for item in parse_locator_definitions(locator_file)}
        page_specific_snapshots = _owned_snapshots(class_name, snapshots)
        for prompt_spec in prompt_specs:
            prompt = str(prompt_spec.get('prompt', '')).strip()
            step = _step_from_locator_prompt(prompt, class_name)
            locator_key = str(prompt_spec.get('key_hint', '')).strip() or _prompt_locator_key(step)
            if locator_key in existing_defs:
                decisions.append({
                    "page_class": class_name,
                    "locator_file": str(locator_file),
                    "locator_key": locator_key,
                    "status": "reused_existing_locator",
                    "candidate_count": 0,
                    "prompt": prompt,
                })
                continue
            candidates = resolve_locator_candidates(step, page_specific_snapshots, top_k=8)
            locator_definition = _definition_from_candidates(candidates, step)
            upsert_locator(locator_file, locator_key, locator_definition, comment=f"Generated from vibe prompt: {prompt}")
            existing_defs = {item.key: item for item in parse_locator_definitions(locator_file)}
            decisions.append({
                "page_class": class_name,
                "locator_file": str(locator_file),
                "locator_key": locator_key,
                "status": "prompt_completed",
                "candidate_count": len(candidates),
                "prompt": prompt,
            })
    return decisions


def prepare_framework(provider: LLMProvider, framework_dir: Path, workspace_dir: Path, report_dir: Path | None = None) -> tuple[Path, list[dict]]:
    for locator_file in sorted(list((framework_dir / 'pageObjects').glob('*.js')) + list((framework_dir / 'pageObjects').glob('*.ts'))):
        ensure_locator_file(locator_file)
    for page_file in sorted(list((framework_dir / 'pages').glob('*.js')) + list((framework_dir / 'pages').glob('*.ts'))):
        matching_locator = framework_dir / "pageObjects" / page_file.name
        if matching_locator.exists():
            ensure_page_file(page_file, matching_locator)

    manifest = analyze_framework(framework_dir)
    snapshots = load_dom_inventory(workspace_dir)
    decisions: list[dict] = []

    capture_catalog = workspace_dir / 'dom' / 'guided_capture_catalog.json'
    if capture_catalog.exists():
        catalog_report, catalog_decisions = materialize_pageobjects_from_catalog(framework_dir, capture_catalog, report_dir=report_dir)
        decisions.extend([{**item, "decision_type": "guided_catalog_locator"} for item in catalog_decisions])
        manifest = analyze_framework(framework_dir)

    page_catalog_decisions = materialize_page_catalogs(
        framework_dir=framework_dir,
        manifest=manifest,
        snapshots=snapshots,
        report_dir=report_dir,
    )
    decisions.extend([{**item, "decision_type": "catalog_locator"} for item in page_catalog_decisions])

    manifest = analyze_framework(framework_dir)
    scaffold_decisions = scaffold_page_objects(
        framework_dir,
        manifest,
        page_catalog_decisions,
        required_classes=_required_classes(manifest),
    )
    decisions.extend([{**item, "decision_type": "normalize_existing_page_pair"} for item in scaffold_decisions])

    manifest = analyze_framework(framework_dir)
    prompt_decisions = _complete_locator_prompts(manifest, snapshots)
    decisions.extend([{**item, "decision_type": "complete_locator_prompt"} for item in prompt_decisions])

    manifest = analyze_framework(framework_dir)
    for method in manifest.methods:
        if not method.is_incomplete:
            continue
        step = _infer_step_from_method(method)
        page_file = Path(method.file_path)
        locator_file = page_object_file_for_class(framework_dir, manifest, method.class_name)
        if not locator_file.exists():
            decisions.append({
                "decision_type": "complete_incomplete_method",
                "class_name": method.class_name,
                "method_name": method.method_name,
                "status": "skipped_missing_locator_file",
                "step": step.to_dict(),
            })
            continue
        page_specific_snapshots = _owned_snapshots(method.class_name, snapshots)
        candidates = resolve_locator_candidates(step, page_specific_snapshots, top_k=8)
        payload = complete_or_create_method(
            provider=provider,
            step=step,
            class_name=method.class_name,
            page_file=page_file,
            locator_file=locator_file,
            existing_method=method,
            locator_candidates=candidates,
        )
        decisions.append({
            "decision_type": "complete_incomplete_method",
            "class_name": method.class_name,
            "method_name": method.method_name,
            "status": "patched",
            "step": step.to_dict(),
            "candidate_count": len(candidates),
            "locator_key": payload.get("locator_key", ""),
            "reason": payload.get("explanation", ""),
        })

    healed = self_heal_framework(provider, framework_dir, output_dir=report_dir)
    decisions.extend([{**item, "decision_type": "self_heal"} for item in healed])

    refreshed = analyze_framework(framework_dir)
    audit = _locator_coverage_audit(framework_dir, refreshed, decisions)
    manifest_path = write_manifest(refreshed, workspace_dir)
    if report_dir:
        report_dir.mkdir(parents=True, exist_ok=True)
        (report_dir / "framework_prepare_report.json").write_bytes(orjson.dumps(decisions, option=orjson.OPT_INDENT_2))
        (report_dir / "locator_coverage_audit.json").write_bytes(orjson.dumps(audit, option=orjson.OPT_INDENT_2))
    return manifest_path, decisions
