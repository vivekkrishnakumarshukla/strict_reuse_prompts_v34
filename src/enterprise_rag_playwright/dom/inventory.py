from __future__ import annotations

import re
from typing import List
from urllib.parse import urlparse

from enterprise_rag_playwright.models.domain import DOMElement, RouteSnapshot

EXTRACT_SCRIPT = r"""
() => {
  function escapeXPathLiteral(value) {
    if (value == null) return "''";
    const text = String(value);
    if (!text.includes("'")) return `'${text}'`;
    if (!text.includes('"')) return `"${text}"`;
    return 'concat(' + text.split("'").map((part, index) => {
      const literal = `'${part}'`;
      return index === 0 ? literal : `, "'", ${literal}`;
    }).join('') + ')';
  }

  function qsaCount(selector) {
    try { return document.querySelectorAll(selector).length; } catch (e) { return 0; }
  }

  function xpathCount(expr) {
    try {
      const result = document.evaluate(`count(${expr})`, document, null, XPathResult.NUMBER_TYPE, null);
      return Math.round(result.numberValue || 0);
    } catch (e) {
      return 0;
    }
  }

  function cssPath(el) {
    if (!(el instanceof Element)) return '';
    const parts = [];
    let node = el;
    let depth = 0;
    while (node && node.nodeType === Node.ELEMENT_NODE && depth < 12) {
      let selector = node.nodeName.toLowerCase();
      if (node.id) {
        selector += `#${CSS.escape(node.id)}`;
        parts.unshift(selector);
        break;
      }
      const attrs = ['data-testid', 'data-test', 'data-qa', 'name', 'href'];
      let anchored = false;
      for (const attr of attrs) {
        const value = node.getAttribute(attr);
        if (value) {
          selector += `[${attr}=${JSON.stringify(value)}]`;
          parts.unshift(selector);
          anchored = true;
          break;
        }
      }
      if (!anchored) {
        let sibling = node;
        let nth = 1;
        while ((sibling = sibling.previousElementSibling)) {
          if (sibling.nodeName.toLowerCase() === node.nodeName.toLowerCase()) nth++;
        }
        selector += `:nth-of-type(${nth})`;
        parts.unshift(selector);
      }
      node = node.parentElement;
      depth += 1;
    }
    return parts.join(' > ');
  }

  function jsPath(el) {
    const path = cssPath(el);
    return path ? `document.querySelector(${JSON.stringify(path)})` : '';
  }

  function absoluteXpath(el) {
    if (!(el instanceof Element)) return '';
    if (el === document.body) return '/html/body';
    const parts = [];
    let node = el;
    while (node && node.nodeType === Node.ELEMENT_NODE) {
      const tag = node.nodeName.toLowerCase();
      let index = 1;
      let sibling = node.previousElementSibling;
      while (sibling) {
        if (sibling.nodeName.toLowerCase() === tag) index++;
        sibling = sibling.previousElementSibling;
      }
      parts.unshift(`${tag}[${index}]`);
      node = node.parentElement;
    }
    return '/' + parts.join('/');
  }

  function devtoolsLikeXPath(el) {
    if (!(el instanceof Element)) return '';

    if (el.id) {
      const byId = `//*[@id=${escapeXPathLiteral(el.id)}]`;
      if (xpathCount(byId) === 1) return byId;
    }

    const tag = el.tagName.toLowerCase();
    const attrPairs = [
      ['data-testid', el.getAttribute('data-testid')],
      ['data-test', el.getAttribute('data-test')],
      ['data-qa', el.getAttribute('data-qa')],
      ['name', el.getAttribute('name')],
      ['href', tag === 'a' ? el.getAttribute('href') : ''],
      ['type', tag === 'input' ? el.getAttribute('type') : ''],
      ['value', (tag === 'input' || tag === 'button') ? el.getAttribute('value') : ''],
    ];

    for (const [attr, raw] of attrPairs) {
      if (!raw) continue;
      const anyTag = `//*[@${attr}=${escapeXPathLiteral(raw)}]`;
      if (xpathCount(anyTag) === 1) return anyTag;
      const tagScoped = `//${tag}[@${attr}=${escapeXPathLiteral(raw)}]`;
      if (xpathCount(tagScoped) === 1) return tagScoped;
    }

    const text = ((el.innerText || el.textContent || '') || '').trim().replace(/\s+/g, ' ');
    if (text && text.length <= 120) {
      const exactText = `//${tag}[normalize-space(.)=${escapeXPathLiteral(text)}]`;
      if (xpathCount(exactText) === 1) return exactText;
    }

    return absoluteXpath(el);
  }

  function inferredRole(el) {
    const explicit = el.getAttribute('role');
    if (explicit) return explicit;
    const tag = el.tagName.toLowerCase();
    if (tag === 'button') return 'button';
    if (tag === 'a' && el.getAttribute('href')) return 'link';
    if (tag === 'input') {
      const type = (el.getAttribute('type') || 'text').toLowerCase();
      if (['submit', 'button', 'reset'].includes(type)) return 'button';
      if (type === 'checkbox') return 'checkbox';
      if (type === 'radio') return 'radio';
      return 'textbox';
    }
    if (tag === 'select') return 'combobox';
    if (tag === 'textarea') return 'textbox';
    return '';
  }

  function isInteractive(el, role) {
    const tag = el.tagName.toLowerCase();
    if (['button', 'input', 'select', 'textarea'].includes(tag)) return true;
    if (tag === 'a' && !!el.getAttribute('href')) return true;
    if (role && ['button', 'link', 'textbox', 'combobox', 'checkbox', 'radio', 'tab', 'menuitem', 'option'].includes(role)) return true;
    if (el.hasAttribute('contenteditable')) return true;
    if (typeof el.onclick === 'function') return true;
    if (el.getAttribute('tabindex') && el.getAttribute('tabindex') !== '-1') return true;
    return false;
  }

  function directText(el) {
    const chunks = [];
    for (const node of Array.from(el.childNodes)) {
      if (node.nodeType === Node.TEXT_NODE) chunks.push((node.textContent || '').trim());
    }
    return chunks.join(' ').replace(/\s+/g, ' ').trim();
  }

  function visible(el) {
    return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  }

  function labelText(el) {
    if (el.labels && el.labels.length) {
      return Array.from(el.labels).map(x => (x.innerText || x.textContent || '').trim()).join(' ').trim();
    }
    const labelledBy = el.getAttribute('aria-labelledby');
    if (labelledBy) {
      return labelledBy.split(/\s+/).map(id => {
        const ref = document.getElementById(id);
        return ref ? ((ref.innerText || ref.textContent || '').trim()) : '';
      }).filter(Boolean).join(' ').trim();
    }
    return '';
  }

  function accessibleName(el, role, label, text, value) {
    return (
      el.getAttribute('aria-label') ||
      label ||
      el.getAttribute('placeholder') ||
      el.getAttribute('title') ||
      text ||
      value ||
      el.getAttribute('name') ||
      el.id ||
      ''
    ).trim();
  }

  function isContainerish(el, interactive, tag) {
    return !interactive && ['div', 'span', 'section', 'article', 'main', 'header', 'footer', 'form', 'ul', 'ol'].includes(tag) &&
      el.querySelector('button, input, select, textarea, a[href], [role="button"], [role="link"], [role="textbox"], [role="combobox"], [role="checkbox"], [role="radio"]');
  }

  function bestCss(el, tag) {
    const candidates = [];
    if (el.id) candidates.push({ selector: `#${CSS.escape(el.id)}`, source: 'id' });
    const attrs = [['data-testid', 'data-testid'], ['data-test', 'data-test'], ['data-qa', 'data-qa'], ['name', 'name']];
    for (const [attr, source] of attrs) {
      const value = el.getAttribute(attr);
      if (!value) continue;
      candidates.push({ selector: `[${attr}=${JSON.stringify(value)}]`, source });
      if (attr === 'name') candidates.push({ selector: `${tag}[name=${JSON.stringify(value)}]`, source: 'tag+name' });
    }
    const href = el.getAttribute('href');
    if (href && tag === 'a') candidates.push({ selector: `a[href=${JSON.stringify(href)}]`, source: 'href' });
    const path = cssPath(el);
    if (path) candidates.push({ selector: path, source: 'cssPath' });
    const withCounts = candidates.map(item => ({ ...item, count: qsaCount(item.selector) })).filter(item => item.count > 0);
    withCounts.sort((a, b) => {
      const aStable = a.source !== 'cssPath';
      const bStable = b.source !== 'cssPath';
      if (aStable !== bStable) return aStable ? -1 : 1;
      if ((a.count === 1) !== (b.count === 1)) return a.count === 1 ? -1 : 1;
      return a.count - b.count;
    });
    return withCounts[0] || { selector: '', source: '', count: 0 };
  }

  const selector = [
    'input', 'textarea', 'select', 'button', 'a[href]', 'label',
    '[role]', '[data-testid]', '[data-test]', '[data-qa]',
    '[aria-label]', '[placeholder]', '[id]', '[name]', '[title]',
    'h1', 'h2', 'h3', 'h4', 'h5', 'h6'
  ].join(', ');

  const nodes = Array.from(document.querySelectorAll(selector));
  const output = [];
  for (const el of nodes) {
    const tag = el.tagName.toLowerCase();
    const role = inferredRole(el);
    const interactive = isInteractive(el, role);
    const containerish = isContainerish(el, interactive, tag);
    if (containerish) continue;
    if (!visible(el)) continue;

    const label = labelText(el);
    const rawText = ((el.innerText || el.textContent || '') || '').trim().replace(/\s+/g, ' ');
    const direct = directText(el);
    const inputValue = (typeof el.value === 'string' ? el.value : '') || '';
    const displayText = rawText || inputValue;
    const accName = accessibleName(el, role, label, direct || rawText, inputValue);
    const testId = el.getAttribute('data-testid') || el.getAttribute('data-test') || el.getAttribute('data-qa') || '';
    const options = tag === 'select' ? Array.from(el.options).map(o => (o.textContent || '').trim()).filter(Boolean) : [];
    const preferredXpath = devtoolsLikeXPath(el);
    const preferredCssMeta = bestCss(el, tag);

    output.push({
      tag,
      role,
      text: displayText.slice(0, 160),
      label,
      placeholder: el.getAttribute('placeholder') || '',
      input_type: el.getAttribute('type') || '',
      test_id: testId,
      element_id: el.id || '',
      name: el.getAttribute('name') || '',
      css_path: cssPath(el),
      href: el.getAttribute('href') || '',
      value: inputValue,
      options,
      frame_path: 'main',
      visible: true,
      url: window.location.href,
      aria_label: el.getAttribute('aria-label') || '',
      title: el.getAttribute('title') || '',
      xpath: absoluteXpath(el),
      accessible_name: accName.slice(0, 160),
      direct_text: direct.slice(0, 160),
      interactive,
      containerish,
      outer_html: (el.outerHTML || '').slice(0, 4000),
      js_path: jsPath(el),
      preferred_css: preferredCssMeta.selector || '',
      preferred_xpath: preferredXpath || '',
      css_match_count: Number.isFinite(preferredCssMeta.count) ? preferredCssMeta.count : 0,
      xpath_match_count: preferredXpath ? xpathCount(preferredXpath) : 0,
    });
  }
  return output.slice(0, 3000);
}
"""

_ROUTE_NUMERIC = re.compile(r"/\d+(?=/|$)")
_ROUTE_UUID = re.compile(r"/[0-9a-f]{8,}(?=/|$)", re.I)


def normalize_route_template(url: str) -> str:
    parsed = urlparse(url)
    path = parsed.path or '/'
    path = _ROUTE_NUMERIC.sub('/:id', path)
    path = _ROUTE_UUID.sub('/:id', path)
    path = re.sub(r'/+', '/', path)
    return f"{parsed.scheme}://{parsed.netloc}{path}"


async def snapshot_page(page, current_url: str, max_elements: int, discovery_source: str = 'direct') -> RouteSnapshot:
    title = await page.title()
    raw_elements = await page.evaluate(EXTRACT_SCRIPT)
    elements: List[DOMElement] = [DOMElement(**item) for item in raw_elements[:max_elements]]
    links = [item.href for item in elements if item.href and (item.href.startswith('/') or item.href.startswith('http'))]
    return RouteSnapshot(url=current_url, title=title, discovered_links=links, elements=elements, route_template=normalize_route_template(current_url), discovery_source=discovery_source)
