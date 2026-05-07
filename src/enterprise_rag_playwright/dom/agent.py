from __future__ import annotations

from collections import deque
from pathlib import Path
from urllib.parse import urljoin, urlparse
import re

import orjson
from playwright.async_api import async_playwright

from enterprise_rag_playwright.logging_utils import get_logger
from enterprise_rag_playwright.models.domain import DOMElement, RouteSnapshot
from enterprise_rag_playwright.dom.inventory import snapshot_page, normalize_route_template

logger = get_logger(__name__)

_DEFAULT_KEYWORDS = [
    'menu', 'nav', 'navigation', 'open', 'view', 'details', 'new', 'create', 'next', 'continue',
    'review', 'cart', 'checkout', 'submit', 'finish', 'inventory', 'products', 'submission', 'submissions',
    'dashboard', 'home', 'settings', 'search', 'wizard', 'start', 'proceed', 'edit'
]


def _compile_nav_regex(nav_keywords: list[str] | None) -> re.Pattern[str]:
    parts = [re.escape(item.strip()) for item in (nav_keywords or _DEFAULT_KEYWORDS) if item.strip()]
    return re.compile('|'.join(parts), re.I) if parts else re.compile(r'.^')


async def _safe_wait(page, timeout_ms: int) -> None:
    try:
        await page.wait_for_load_state('networkidle', timeout=min(timeout_ms, 9000))
    except Exception:
        try:
            await page.wait_for_load_state('domcontentloaded', timeout=min(timeout_ms, 4000))
        except Exception:
            return


async def _execute_click_plan(page, current_url: str, click_plan: list[dict] | None, timeout_ms: int) -> None:
    if not click_plan:
        return
    for plan in click_plan:
        url_pattern = str(plan.get('url_pattern', '')).strip()
        if url_pattern and url_pattern not in current_url:
            continue
        for action in plan.get('actions', []):
            kind = action.get('type', 'click')
            locator = action.get('locator', '')
            value = action.get('value', '')
            timeout = int(action.get('timeout_ms', timeout_ms))
            try:
                target = page.locator(locator).first if locator else None
                if kind == 'click' and target:
                    await target.click(timeout=timeout)
                elif kind == 'fill' and target:
                    await target.fill(str(value), timeout=timeout)
                elif kind == 'hover' and target:
                    await target.hover(timeout=timeout)
                elif kind == 'press' and target:
                    await target.press(str(value), timeout=timeout)
                elif kind == 'wait_for' and target:
                    await target.wait_for(timeout=timeout)
                elif kind == 'sleep':
                    await page.wait_for_timeout(int(value or 1000))
                await _safe_wait(page, timeout)
            except Exception as exc:
                logger.debug('Agent click-plan action failed on %s: %s', current_url, exc)


def _label_for_element(element: DOMElement) -> str:
    return ' '.join(filter(None, [
        element.accessible_name, element.label, element.aria_label, element.direct_text,
        element.text, element.title, element.element_id, element.name, element.test_id, element.href,
    ])).strip()


def _selector_for_element(element: DOMElement) -> str:
    if element.preferred_css and (element.css_match_count == 1 or '#' in element.preferred_css or '[data-' in element.preferred_css or '[name=' in element.preferred_css or '[href=' in element.preferred_css):
        return element.preferred_css
    if element.preferred_xpath:
        return f"xpath={element.preferred_xpath}"
    if element.element_id:
        return f"#{element.element_id}"
    if element.test_id:
        return f"[data-testid='{element.test_id}'], [data-test='{element.test_id}'], [data-qa='{element.test_id}']"
    if element.name:
        return f"[name='{element.name}']"
    if element.href and element.tag == 'a':
        return f"a[href='{element.href}']"
    if element.xpath:
        return f"xpath={element.xpath}"
    return ''


def _same_origin(url: str, origin: str) -> bool:
    return url.startswith(origin) or url.startswith('/')


def _is_probable_nav_candidate(element: DOMElement, nav_regex: re.Pattern[str], route_hints: list[str] | None) -> bool:
    if not element.visible or not element.interactive or element.containerish:
        return False
    label = _label_for_element(element).lower()
    href = (element.href or '').lower()
    if href and any(token.lower() in href for token in (route_hints or [])):
        return True
    if label and any(token.lower() in label for token in (route_hints or [])):
        return True
    if href and nav_regex.search(href):
        return True
    if label and nav_regex.search(label):
        return True
    # allow likely route-opening controls even if keywords do not match
    return bool(element.href) or bool(element.element_id or element.test_id or element.name)


def _candidate_controls(snapshot: RouteSnapshot, nav_regex: re.Pattern[str], route_hints: list[str] | None, max_actions_per_page: int) -> list[DOMElement]:
    ranked: list[tuple[int, DOMElement]] = []
    for element in snapshot.elements:
        if not _is_probable_nav_candidate(element, nav_regex, route_hints):
            continue
        score = 0
        if element.href:
            score += 6
        if element.tag == 'a':
            score += 3
        if element.role == 'button' or element.tag == 'button':
            score += 3
        if element.preferred_css and element.css_match_count == 1:
            score += 2
        if element.preferred_xpath and element.xpath_match_count == 1:
            score += 2
        label = _label_for_element(element).lower()
        if nav_regex.search(label):
            score += 3
        ranked.append((score, element))
    seen: set[str] = set()
    output: list[DOMElement] = []
    for _, element in sorted(ranked, key=lambda item: item[0], reverse=True):
        selector = _selector_for_element(element)
        if not selector or selector in seen:
            continue
        seen.add(selector)
        output.append(element)
        if len(output) >= max_actions_per_page:
            break
    return output


def _merge_snapshots(existing: list[RouteSnapshot], new_items: list[RouteSnapshot], revisit_template_limit: int) -> list[RouteSnapshot]:
    by_template: dict[str, list[RouteSnapshot]] = {}
    for snap in [*existing, *new_items]:
        template = snap.route_template or normalize_route_template(snap.url)
        bucket = by_template.setdefault(template, [])
        if not any(item.url == snap.url for item in bucket):
            bucket.append(snap)
    merged: list[RouteSnapshot] = []
    for bucket in by_template.values():
        merged.extend(bucket[:revisit_template_limit])
    return merged


def save_agent_capture_report(captures: list[dict], workspace_dir: Path) -> Path:
    target = workspace_dir / 'dom' / 'agent_capture_report.json'
    target.write_bytes(orjson.dumps(captures, option=orjson.OPT_INDENT_2))
    return target


async def autonomous_explore_application(
    base_url: str,
    storage_state: str | None,
    initial_urls: list[str],
    max_pages: int,
    max_depth: int,
    max_actions_per_page: int,
    revisit_template_limit: int,
    max_elements_per_page: int,
    timeout_ms: int,
    click_plan: list[dict] | None = None,
    dynamic_route_hints: list[str] | None = None,
    nav_keywords: list[str] | None = None,
) -> tuple[list[RouteSnapshot], list[dict]]:
    parsed = urlparse(base_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    nav_regex = _compile_nav_regex(nav_keywords)
    queue = deque([(url, 0) for url in initial_urls if url])
    visited_urls: set[str] = set()
    visited_templates: dict[str, int] = {}
    snapshots: list[RouteSnapshot] = []
    captures: list[dict] = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context_kwargs = {}
        if storage_state:
            context_kwargs['storage_state'] = storage_state
        context = await browser.new_context(**context_kwargs)

        while queue and len(snapshots) < max_pages:
            url, depth = queue.popleft()
            if url in visited_urls or depth > max_depth:
                continue
            visited_urls.add(url)
            page = await context.new_page()
            page.set_default_timeout(timeout_ms)
            try:
                await page.goto(url, wait_until='domcontentloaded')
                await _safe_wait(page, timeout_ms)
                await _execute_click_plan(page, page.url, click_plan, timeout_ms)
                current_snapshot = await snapshot_page(page, page.url, max_elements_per_page, discovery_source='agent_base')
                template = current_snapshot.route_template or normalize_route_template(current_snapshot.url)
                if visited_templates.get(template, 0) < revisit_template_limit:
                    visited_templates[template] = visited_templates.get(template, 0) + 1
                    snapshots.append(current_snapshot)
                for href in current_snapshot.discovered_links:
                    absolute = urljoin(origin, href)
                    if absolute.startswith(origin):
                        queue.append((absolute, depth + 1))

                if depth >= max_depth:
                    continue

                for element in _candidate_controls(current_snapshot, nav_regex, dynamic_route_hints, max_actions_per_page):
                    selector = _selector_for_element(element)
                    if not selector:
                        continue
                    child = await context.new_page()
                    child.set_default_timeout(timeout_ms)
                    try:
                        await child.goto(current_snapshot.url, wait_until='domcontentloaded')
                        await _safe_wait(child, timeout_ms)
                        await _execute_click_plan(child, child.url, click_plan, timeout_ms)
                        before_url = child.url
                        before_template = normalize_route_template(before_url)
                        await child.locator(selector).first.click(timeout=timeout_ms)
                        await _safe_wait(child, timeout_ms)
                        after_url = child.url
                        after_template = normalize_route_template(after_url)
                        if after_url != before_url or after_template != before_template:
                            new_snapshot = await snapshot_page(child, after_url, max_elements_per_page, discovery_source='agent_click')
                            captures.append({
                                'from_url': current_snapshot.url,
                                'from_template': current_snapshot.route_template,
                                'action_depth': depth,
                                'selector_used': selector,
                                'element_label': _label_for_element(element),
                                'element_id': element.element_id,
                                'element_name': element.name,
                                'element_test_id': element.test_id,
                                'element_href': element.href,
                                'element_outer_html': element.outer_html,
                                'to_url': new_snapshot.url,
                                'to_template': new_snapshot.route_template,
                                'title': new_snapshot.title,
                            })
                            template2 = new_snapshot.route_template or normalize_route_template(new_snapshot.url)
                            if visited_templates.get(template2, 0) < revisit_template_limit:
                                visited_templates[template2] = visited_templates.get(template2, 0) + 1
                                snapshots.append(new_snapshot)
                            if new_snapshot.url not in visited_urls:
                                queue.append((new_snapshot.url, depth + 1))
                            for href in new_snapshot.discovered_links:
                                absolute = urljoin(origin, href)
                                if absolute.startswith(origin):
                                    queue.append((absolute, depth + 1))
                    except Exception as exc:
                        logger.debug('Agent exploration click failed on %s via %s: %s', current_snapshot.url, selector, exc)
                    finally:
                        await child.close()
            except Exception as exc:
                logger.warning('Agent exploration failed on %s: %s', url, exc)
            finally:
                await page.close()

        await context.close()
        await browser.close()
    return _merge_snapshots([], snapshots, revisit_template_limit)[:max_pages], captures
