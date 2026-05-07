from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import orjson
from playwright.async_api import async_playwright


def _compute_route_template(url: str) -> str:
    import re
    url = re.sub(r'/\d+(?=/|$)', '/:id', url)
    url = re.sub(r'/[0-9a-fA-F-]{8,}(?=/|$)', '/:id', url)
    return url


_CAPTURE_SCRIPT = r"""
(() => {
  if (window.__ragCaptureInstalled) return;
  window.__ragCaptureInstalled = true;

  function stableCss(el) {
    if (!el || !(el instanceof Element)) return '';
    if (el.id) return `#${CSS.escape(el.id)}`;
    for (const attr of ['data-test','data-testid','data-qa','name','href']) {
      const value = el.getAttribute(attr);
      if (value) {
        if (attr === 'href') return `${el.tagName.toLowerCase()}[href=${JSON.stringify(value)}]`;
        return `${el.tagName.toLowerCase()}[${attr}=${JSON.stringify(value)}]`;
      }
    }
    const parts = [];
    let node = el;
    while (node && node.nodeType === Node.ELEMENT_NODE && parts.length < 6) {
      let selector = node.tagName.toLowerCase();
      const siblings = node.parentElement ? Array.from(node.parentElement.children).filter(child => child.tagName === node.tagName) : [];
      if (siblings.length > 1) selector += `:nth-of-type(${siblings.indexOf(node)+1})`;
      parts.unshift(selector);
      if (node.id) break;
      node = node.parentElement;
    }
    return parts.join(' > ');
  }

  function xpathFor(el) {
    if (!el || !(el instanceof Element)) return '';
    if (el.id) return `//*[@id=${JSON.stringify(el.id)}]`;
    for (const attr of ['data-test','data-testid','data-qa','name','href']) {
      const value = el.getAttribute(attr);
      if (value) return `//${el.tagName.toLowerCase()}[@${attr}=${JSON.stringify(value)}]`;
    }
    const parts = [];
    let node = el;
    while (node && node.nodeType === Node.ELEMENT_NODE) {
      let index = 1;
      let sibling = node.previousElementSibling;
      while (sibling) {
        if (sibling.tagName === node.tagName) index += 1;
        sibling = sibling.previousElementSibling;
      }
      parts.unshift(`${node.tagName.toLowerCase()}[${index}]`);
      node = node.parentElement;
    }
    return '//' + parts.join('/');
  }

  function summary(el) {
    const text = (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
    const directText = Array.from(el.childNodes || []).filter(n => n.nodeType === Node.TEXT_NODE).map(n => n.textContent || '').join(' ').replace(/\s+/g, ' ').trim();
    return {
      tag: el.tagName.toLowerCase(),
      role: el.getAttribute('role') || '',
      id: el.id || '',
      name: el.getAttribute('name') || '',
      href: el.getAttribute('href') || '',
      ariaLabel: el.getAttribute('aria-label') || '',
      title: el.getAttribute('title') || '',
      placeholder: el.getAttribute('placeholder') || '',
      text: text.slice(0, 300),
      directText: directText.slice(0, 120),
      outerHTML: (el.outerHTML || '').slice(0, 2000),
      css: stableCss(el),
      xpath: xpathFor(el),
    };
  }

  async function emit(kind, el) {
    if (!el || !(el instanceof Element)) return;
    const payload = {
      kind,
      url: location.href,
      title: document.title,
      routeTemplate: '',
      element: summary(el),
      ts: Date.now(),
    };
    try {
      if (window.captureLocatorEvent) await window.captureLocatorEvent(payload);
    } catch (_) {}
  }

  document.addEventListener('click', (event) => {
    const el = event.target instanceof Element ? event.target.closest('button, a, input, select, textarea, [role="button"], [role="link"], [role="textbox"], [role="combobox"], [data-test], [data-testid], [data-qa]') || event.target : null;
    emit('click', el);
  }, true);

  document.addEventListener('change', (event) => {
    const el = event.target instanceof Element ? event.target : null;
    emit('change', el);
  }, true);

  document.addEventListener('input', (event) => {
    const el = event.target instanceof Element ? event.target : null;
    emit('input', el);
  }, true);
})();
"""


async def start_guided_capture_session(
    base_url: str,
    session_path: Path,
    storage_state: str | None = None,
    headless: bool = False,
    timeout_ms: int = 15000,
) -> Path:
    session_path.parent.mkdir(parents=True, exist_ok=True)
    captured: list[dict[str, Any]] = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        context_kwargs: dict[str, Any] = {}
        if storage_state:
            context_kwargs['storage_state'] = storage_state
        context = await browser.new_context(**context_kwargs)

        async def _capture_binding(source, payload: dict[str, Any]):
            try:
                payload = dict(payload or {})
                payload['routeTemplate'] = _compute_route_template(str(payload.get('url', '')))
                captured.append(payload)
            except Exception:
                pass

        await context.expose_binding('captureLocatorEvent', _capture_binding)
        await context.add_init_script(_CAPTURE_SCRIPT)
        page = await context.new_page()
        page.set_default_timeout(timeout_ms)
        await page.goto(base_url)
        await page.bring_to_front()

        loop = asyncio.get_running_loop()
        disconnected = loop.create_future()

        def _on_disconnected():
            if not disconnected.done():
                disconnected.set_result(True)

        browser.on('disconnected', _on_disconnected)

        # Keep the headed browser available for manual exploration.
        # Close the browser window when you are done.
        try:
            await disconnected
        finally:
            try:
                if not browser.is_connected():
                    pass
                else:
                    try:
                        await context.close()
                    except Exception:
                        pass
                    try:
                        await browser.close()
                    except Exception:
                        pass
            except Exception:
                pass

    payload = {
        'base_url': base_url,
        'storage_state': storage_state or '',
        'captured_events': captured,
        'event_count': len(captured),
    }
    session_path.write_bytes(orjson.dumps(payload, option=orjson.OPT_INDENT_2))
    return session_path


def load_guided_capture_session(session_path: Path) -> dict[str, Any]:
    if not session_path.exists():
        return {'captured_events': [], 'event_count': 0}
    return orjson.loads(session_path.read_bytes())
