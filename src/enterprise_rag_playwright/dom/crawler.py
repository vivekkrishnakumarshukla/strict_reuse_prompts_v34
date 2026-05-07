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
DEFAULT_NAV_KEYWORDS = [
    'cart', 'checkout', 'review', 'finish', 'continue', 'next', 'submit', 'menu', 'details',
    'inventory', 'products', 'submission', 'submissions', 'new', 'open', 'view', 'edit'
]


def _compile_nav_regex(nav_keywords: list[str] | None) -> re.Pattern[str]:
    parts = [re.escape(item.strip()) for item in (nav_keywords or DEFAULT_NAV_KEYWORDS) if item.strip()]
    return re.compile('|'.join(parts), re.I) if parts else re.compile(r'.^')


async def _safe_wait(page, timeout_ms: int) -> None:
    try:
        await page.wait_for_load_state('networkidle', timeout=min(timeout_ms, 8000))
    except Exception:
        try:
            await page.wait_for_load_state('domcontentloaded', timeout=min(timeout_ms, 3000))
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
                if kind == 'click' and locator:
                    await page.locator(locator).first.click(timeout=timeout)
                elif kind == 'fill' and locator:
                    await page.locator(locator).first.fill(str(value), timeout=timeout)
                elif kind == 'hover' and locator:
                    await page.locator(locator).first.hover(timeout=timeout)
                elif kind == 'press' and locator:
                    await page.locator(locator).first.press(str(value), timeout=timeout)
                elif kind == 'wait_for' and locator:
                    await page.locator(locator).first.wait_for(timeout=timeout)
                elif kind == 'sleep':
                    await page.wait_for_timeout(int(value or 1000))
                await _safe_wait(page, timeout)
            except Exception as exc:
                logger.warning('Click plan action failed on %s: %s', current_url, exc)


def _nav_label(element: DOMElement) -> str:
    return ' '.join(filter(None, [element.accessible_name, element.label, element.aria_label, element.text, element.title, element.element_id, element.name, element.test_id]))


def _selector_for_element(element: DOMElement) -> str:
    if element.element_id:
        return f"#{element.element_id}"
    if element.test_id:
        return f"[data-testid='{element.test_id}'], [data-test='{element.test_id}'], [data-qa='{element.test_id}']"
    if element.name:
        return f"[name='{element.name}']"
    if element.css_path:
        return element.css_path
    if element.xpath:
        return f"xpath={element.xpath}"
    return ''


def _link_is_same_origin(href: str, origin: str) -> bool:
    return href.startswith('/') or href.startswith(origin)


def _link_matches_hints(url: str, hints: list[str] | None) -> bool:
    if not hints:
        return True
    low = url.lower()
    return any(h.lower() in low for h in hints)


def _explorable_controls(snapshot: RouteSnapshot, nav_regex: re.Pattern[str], route_hints: list[str] | None) -> list[DOMElement]:
    controls: list[DOMElement] = []
    for element in snapshot.elements:
        if not element.visible or not element.interactive:
            continue
        label = _nav_label(element)
        if not label and not element.href:
            continue
        if element.href:
            href = element.href.lower()
            if _link_matches_hints(href, route_hints) or nav_regex.search(href):
                controls.append(element)
                continue
        if label and (nav_regex.search(label) or _link_matches_hints(label, route_hints)):
            controls.append(element)
    unique: list[DOMElement] = []
    seen: set[str] = set()
    for item in controls:
        key = _selector_for_element(item) or _nav_label(item)
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique[:20]


async def _explore_controls(context, current_snapshot: RouteSnapshot, timeout_ms: int, max_elements_per_page: int, click_plan: list[dict] | None, nav_regex: re.Pattern[str], route_hints: list[str] | None) -> list[RouteSnapshot]:
    discovered: list[RouteSnapshot] = []
    for element in _explorable_controls(current_snapshot, nav_regex, route_hints):
        selector = _selector_for_element(element)
        if not selector:
            continue
        page = await context.new_page()
        page.set_default_timeout(timeout_ms)
        try:
            await page.goto(current_snapshot.url, wait_until='domcontentloaded')
            await _safe_wait(page, timeout_ms)
            if click_plan:
                await _execute_click_plan(page, page.url, click_plan, timeout_ms)
            before_url = page.url
            before_template = normalize_route_template(before_url)
            await page.locator(selector).first.click(timeout=timeout_ms)
            await _safe_wait(page, timeout_ms)
            after_url = page.url
            after_template = normalize_route_template(after_url)
            if after_url != before_url or after_template != before_template:
                discovered.append(await snapshot_page(page, after_url, max_elements_per_page, discovery_source='clicked_control'))
        except Exception as exc:
            logger.debug('Exploration click failed on %s via %s: %s', current_snapshot.url, selector, exc)
        finally:
            await page.close()
    return discovered


async def crawl_same_origin(
    base_url: str,
    storage_state: str | None,
    max_pages: int,
    max_elements_per_page: int,
    timeout_ms: int,
    seed_urls: list[str] | None = None,
    click_plan: list[dict] | None = None,
    dynamic_route_hints: list[str] | None = None,
    nav_keywords: list[str] | None = None,
) -> list[RouteSnapshot]:
    parsed = urlparse(base_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    queue = deque([base_url, *(seed_urls or [])])
    visited_urls: set[str] = set()
    visited_templates: dict[str, int] = {}
    snapshots: list[RouteSnapshot] = []
    nav_regex = _compile_nav_regex(nav_keywords)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context_kwargs = {}
        if storage_state:
            context_kwargs['storage_state'] = storage_state
        context = await browser.new_context(**context_kwargs)
        page = await context.new_page()
        page.set_default_timeout(timeout_ms)

        while queue and len(snapshots) < max_pages:
            url = queue.popleft()
            if url in visited_urls:
                continue
            visited_urls.add(url)
            try:
                logger.info('Scanning route: %s', url)
                await page.goto(url, wait_until='domcontentloaded')
                await _safe_wait(page, timeout_ms)
                await _execute_click_plan(page, page.url, click_plan, timeout_ms)
                snap = await snapshot_page(page, page.url, max_elements_per_page, discovery_source='direct')
                template = snap.route_template or normalize_route_template(snap.url)
                visit_count = visited_templates.get(template, 0)
                if visit_count < 2:
                    visited_templates[template] = visit_count + 1
                    snapshots.append(snap)
                for href in snap.discovered_links:
                    absolute = urljoin(origin, href)
                    if absolute.startswith(origin) and absolute not in visited_urls:
                        queue.append(absolute)
                for extra in await _explore_controls(context, snap, timeout_ms, max_elements_per_page, click_plan, nav_regex, dynamic_route_hints):
                    extra_template = extra.route_template or normalize_route_template(extra.url)
                    if visited_templates.get(extra_template, 0) < 2 and extra.url not in visited_urls:
                        queue.append(extra.url)
                    if visited_templates.get(extra_template, 0) < 1:
                        visited_templates[extra_template] = visited_templates.get(extra_template, 0) + 1
                        snapshots.append(extra)
                        for href in extra.discovered_links:
                            absolute = urljoin(origin, href)
                            if absolute.startswith(origin) and absolute not in visited_urls:
                                queue.append(absolute)
            except Exception as exc:
                logger.warning('Failed to scan route %s: %s', url, exc)

        await context.close()
        await browser.close()
    return snapshots[:max_pages]


def save_dom_inventory(snapshots, workspace_dir: Path) -> Path:
    target = workspace_dir / 'dom' / 'dom_inventory.json'
    target.write_bytes(orjson.dumps([s.to_dict() for s in snapshots], option=orjson.OPT_INDENT_2))
    return target


def load_dom_inventory(workspace_dir: Path) -> list[RouteSnapshot]:
    path = workspace_dir / 'dom' / 'dom_inventory.json'
    if not path.exists():
        return []
    payload = orjson.loads(path.read_bytes())
    snapshots: list[RouteSnapshot] = []
    for snap in payload:
        elements = [DOMElement(**element) for element in snap.get('elements', [])]
        snapshots.append(RouteSnapshot(
            url=snap['url'],
            title=snap.get('title', ''),
            discovered_links=snap.get('discovered_links', []),
            elements=elements,
            route_template=snap.get('route_template', ''),
            discovery_source=snap.get('discovery_source', 'direct'),
        ))
    return snapshots
