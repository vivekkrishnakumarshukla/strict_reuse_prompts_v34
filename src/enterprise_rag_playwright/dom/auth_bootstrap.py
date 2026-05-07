from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urljoin

import orjson
from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from playwright.async_api import async_playwright

from enterprise_rag_playwright.config import Settings
from enterprise_rag_playwright.logging_utils import get_logger

logger = get_logger(__name__)

USERNAME_PATTERNS = [r"username", r"user name", r"email", r"login", r"user id"]
PASSWORD_PATTERNS = [r"password", r"passcode", r"pin"]
SUBMIT_PATTERNS = [r"sign in", r"log in", r"login", r"submit", r"continue", r"next"]


def _regex_union(parts: list[str]) -> re.Pattern[str]:
    return re.compile("|".join(parts), re.I)


def auth_metadata_path(storage_state_path: Path) -> Path:
    return storage_state_path.with_suffix('.meta.json')


async def _first_working(page, locators: list, action: str = "visible", value: str = "", timeout: int = 2500):
    for locator in locators:
        try:
            candidate = locator.first
            if action == "visible":
                await candidate.wait_for(state="visible", timeout=timeout)
                return candidate
            if action == "fill":
                await candidate.wait_for(state="visible", timeout=timeout)
                await candidate.fill(value, timeout=timeout)
                return candidate
            if action == "click":
                await candidate.wait_for(state="visible", timeout=timeout)
                await candidate.click(timeout=timeout)
                return candidate
        except Exception:
            continue
    return None


async def _resolve_username_field(page, settings: Settings):
    candidates = []
    if settings.auth_username_selector:
        candidates.append(page.locator(settings.auth_username_selector))
    regex = _regex_union(USERNAME_PATTERNS)
    candidates.extend([
        page.get_by_label(regex),
        page.get_by_placeholder(regex),
        page.locator('input[autocomplete="username"]'),
        page.locator('input[type="email"]'),
        page.locator('input[name*="user" i], input[id*="user" i], input[name*="email" i], input[id*="email" i], input[name*="login" i], input[id*="login" i]'),
    ])
    return await _first_working(page, candidates, action="visible")


async def _resolve_password_field(page, settings: Settings):
    candidates = []
    if settings.auth_password_selector:
        candidates.append(page.locator(settings.auth_password_selector))
    regex = _regex_union(PASSWORD_PATTERNS)
    candidates.extend([
        page.get_by_label(regex),
        page.get_by_placeholder(regex),
        page.locator('input[type="password"]'),
        page.locator('input[name*="pass" i], input[id*="pass" i], input[name*="pin" i], input[id*="pin" i]'),
    ])
    return await _first_working(page, candidates, action="visible")


async def _resolve_submit(page, settings: Settings):
    candidates = []
    if settings.auth_submit_selector:
        candidates.append(page.locator(settings.auth_submit_selector))
    regex = _regex_union(SUBMIT_PATTERNS)
    candidates.extend([
        page.get_by_role("button", name=regex),
        page.locator('button[type="submit"], input[type="submit"]'),
        page.locator('button, input[type="button"], input[type="submit"]'),
    ])
    return await _first_working(page, candidates, action="visible")


async def bootstrap_auth_state(settings: Settings, base_url: str, timeout_ms: int | None = None) -> Path:
    if not settings.auth_username or not settings.auth_password:
        raise ValueError("AUTH_USERNAME and AUTH_PASSWORD must be set to bootstrap auth state.")

    timeout = timeout_ms or settings.dom_navigation_timeout_ms
    login_url = settings.auth_login_url or base_url
    target = settings.auth_storage_state_path
    if not target.is_absolute():
        target = Path.cwd() / target
    target.parent.mkdir(parents=True, exist_ok=True)

    final_url = login_url
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context()
        page = await context.new_page()
        page.set_default_timeout(timeout)
        logger.info("Bootstrapping auth state via UI login: %s", login_url)
        await page.goto(login_url, wait_until="domcontentloaded")

        username_field = await _resolve_username_field(page, settings)
        if username_field is None:
            raise RuntimeError("Unable to find username/email field during auth bootstrap.")
        await username_field.fill(settings.auth_username)

        password_field = await _resolve_password_field(page, settings)
        if password_field is None:
            raise RuntimeError("Unable to find password field during auth bootstrap.")
        await password_field.fill(settings.auth_password)

        submit = await _resolve_submit(page, settings)
        if submit is None:
            raise RuntimeError("Unable to find login/submit button during auth bootstrap.")
        await submit.click()

        post_login_url = settings.auth_post_login_url.strip()
        success_url_contains = settings.auth_success_url_contains.strip()
        success_selector = settings.auth_success_selector.strip()

        if post_login_url:
            post_login_pattern = re.compile(re.escape(post_login_url) if post_login_url.startswith('http') else rf'.*{re.escape(post_login_url)}.*', re.I)
            try:
                await page.wait_for_url(post_login_pattern, timeout=timeout)
            except Exception:
                target_url = post_login_url if post_login_url.startswith('http') else urljoin(base_url, post_login_url)
                await page.goto(target_url, wait_until="domcontentloaded")
        elif success_url_contains:
            await page.wait_for_url(re.compile(rf'.*{re.escape(success_url_contains)}.*', re.I), timeout=timeout)
        elif success_selector:
            await page.locator(success_selector).first.wait_for(state="visible", timeout=timeout)
        else:
            try:
                await page.wait_for_load_state("networkidle", timeout=min(timeout, 10000))
            except PlaywrightTimeoutError:
                pass
            await page.wait_for_timeout(settings.auth_wait_after_submit_ms)
            if page.url.rstrip("/") == login_url.rstrip("/"):
                raise RuntimeError(
                    "Auth bootstrap could not verify login success. Set AUTH_SUCCESS_SELECTOR or AUTH_SUCCESS_URL_CONTAINS in .env."
                )

        final_url = page.url
        await context.storage_state(path=str(target))
        await context.close()
        await browser.close()

    metadata = {
        'login_url': login_url,
        'final_url': final_url,
        'storage_state': str(target),
    }
    auth_metadata_path(target).write_bytes(orjson.dumps(metadata, option=orjson.OPT_INDENT_2))
    logger.info("Saved authenticated storage state -> %s", target)
    return target


def load_auth_metadata(storage_state_path: Path) -> dict:
    path = auth_metadata_path(storage_state_path)
    if not path.exists():
        return {}
    return orjson.loads(path.read_bytes())


def write_auth_report(report_dir: Path, payload: dict) -> Path:
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / "auth_bootstrap_report.json"
    path.write_bytes(orjson.dumps(payload, option=orjson.OPT_INDENT_2))
    return path
