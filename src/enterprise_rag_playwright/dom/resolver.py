from __future__ import annotations

import re
from urllib.parse import urlparse

from enterprise_rag_playwright.dom.locator_ranker import rank_element_to_locators
from enterprise_rag_playwright.models.domain import LocatorCandidate, RouteSnapshot, StepAction

_GENERIC = {'button', 'buttons', 'field', 'fields', 'input', 'inputs', 'page', 'title', 'link', 'text', 'option', 'select', 'checkbox', 'tab', 'menu'}


def _terms(text: str) -> set[str]:
    return {token for token in re.findall(r"[A-Za-z0-9_+\-/]+", (text or '').lower()) if token}


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9+/_-]+", " ", (text or '').lower()).strip()


def _page_hint_boost(step: StepAction, snapshot: RouteSnapshot) -> int:
    hint = _normalize(step.page_hint or '')
    if not hint:
        return 0
    bag = ' '.join([snapshot.url, snapshot.title, snapshot.route_template or ''])
    return 5 if hint and hint in _normalize(bag) else 0


def _action_allows(step: StepAction, element) -> bool:
    action = (step.action or '').lower()
    if action == 'fill':
        return element.tag in {'input', 'textarea'} or element.role == 'textbox'
    if action == 'select':
        return element.tag == 'select' or element.role == 'combobox'
    if action == 'click':
        return element.interactive
    return True


def _element_names(element) -> list[str]:
    return [
        element.accessible_name or '', element.label or '', element.aria_label or '', element.placeholder or '',
        element.title or '', element.direct_text or '', element.text or '', element.element_id or '',
        element.name or '', element.test_id or '', element.href or '',
    ]


def _target_phrase(step: StepAction) -> str:
    raw = step.target or step.expected or step.raw_text or ''
    angle = re.search(r"<([^>]+)>", raw)
    if angle:
        return angle.group(1).strip()
    quoted = re.search(r"['\"]([^'\"]+)['\"]", raw)
    if quoted:
        return quoted.group(1).strip()
    cleaned = re.sub(r"\b(?:click|tap|press|enter|type|fill|select|choose|verify|assert|open|navigate|goto|button|link|field|input|textbox|dropdown)\b", " ", raw, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip()


def _strong_target_terms(step: StepAction) -> set[str]:
    tokens = _terms(' '.join(filter(None, [step.target, step.expected, _target_phrase(step), step.raw_text])))
    return {t for t in tokens if t not in _GENERIC and len(t) > 1}


def _extract_href_terms(step: StepAction) -> set[str]:
    text = ' '.join(filter(None, [step.raw_text, step.target, step.expected, step.page_hint]))
    found = set(re.findall(r"/(?:[A-Za-z0-9_-]+/?)+", text))
    terms = set()
    for item in found:
        terms.update(_terms(item))
    return terms


def _href_bonus(step: StepAction, element) -> float:
    href = (element.href or '').lower()
    if not href:
        return 0.0
    bonus = 0.0
    path = urlparse(href).path.lower()
    path_terms = _terms(path)
    target_terms = _strong_target_terms(step)
    if target_terms:
        overlap = len(target_terms & path_terms)
        bonus += min(0.9, overlap * 0.25)
    explicit_terms = _extract_href_terms(step)
    if explicit_terms:
        overlap = len(explicit_terms & path_terms)
        bonus += min(1.0, overlap * 0.35)
    phrase = _normalize(_target_phrase(step))
    if phrase and phrase in _normalize(path):
        bonus += 0.6
    return bonus


def _exact_text_bonus(step: StepAction, element) -> float:
    target = _normalize(_target_phrase(step))
    if not target:
        return 0.0
    bonus = 0.0
    names = [_normalize(name) for name in _element_names(element) if name]
    if any(name == target for name in names):
        bonus += 1.2
    elif any(target in name for name in names):
        bonus += 0.45
    compact_target = re.sub(r"\bbutton\b", "", target).strip()
    if compact_target and any(name == compact_target for name in names):
        bonus += 0.4
    return bonus


def _exact_token_overlap(step: StepAction, element) -> int:
    target_terms = _strong_target_terms(step)
    if not target_terms:
        return 0
    bag = _terms(' '.join(_element_names(element) + [element.outer_html or '', element.href or '']))
    return len(target_terms & bag)


def _is_exactly_relevant(step: StepAction, element) -> bool:
    if (step.action or '').lower() not in {'click', 'fill', 'select', 'check', 'uncheck'}:
        return True
    target_terms = _strong_target_terms(step)
    if not target_terms:
        return True
    overlap = _exact_token_overlap(step, element)
    if overlap > 0:
        return True
    phrase = _normalize(_target_phrase(step))
    if not phrase:
        return True
    names = [_normalize(name) for name in _element_names(element) if name]
    if any(phrase == name or phrase in name for name in names):
        return True
    return False


def _wrong_name_penalty(step: StepAction, element) -> float:
    if (step.action or '').lower() not in {'click', 'fill', 'select', 'check', 'uncheck'}:
        return 0.0
    overlap = _exact_token_overlap(step, element)
    if overlap:
        return 0.0
    return 1.4 if element.interactive else 0.0


def resolve_locator_candidates(step: StepAction, snapshots: list[RouteSnapshot], top_k: int = 5) -> list[LocatorCandidate]:
    step_terms = _terms(' '.join(filter(None, [step.raw_text, step.target, step.expected, step.page_hint, _target_phrase(step)])))
    ranked: list[LocatorCandidate] = []
    exact_target = _normalize(_target_phrase(step))

    for snap in snapshots:
        page_boost = _page_hint_boost(step, snap)
        for element in snap.elements:
            if not element.visible or not _action_allows(step, element):
                continue
            if not _is_exactly_relevant(step, element):
                continue
            haystack = ' '.join([
                element.accessible_name, element.label, element.aria_label, element.placeholder, element.title,
                element.text, element.direct_text, element.element_id, element.name, element.test_id,
                element.href, element.outer_html, snap.title, snap.url, snap.route_template or '',
            ])
            hay_terms = _terms(haystack)
            overlap = len(step_terms & hay_terms)
            if overlap == 0 and exact_target and exact_target not in _normalize(haystack):
                continue

            name_bonus = _exact_text_bonus(step, element)
            href_bonus = _href_bonus(step, element)
            wrong_penalty = _wrong_name_penalty(step, element)
            for candidate in rank_element_to_locators(element):
                bonus = min(0.45, overlap * 0.06) + (page_boost * 0.1)
                bonus += name_bonus + href_bonus
                if candidate.strategy == 'xpath' and element.xpath_match_count == 1:
                    bonus += 0.4
                if candidate.strategy == 'css' and element.css_match_count == 1:
                    bonus += 0.2
                if element.interactive:
                    bonus += 0.05
                if step.action == 'click' and element.role == 'button':
                    bonus += 0.1
                if step.action == 'click' and element.href:
                    bonus += 0.15
                if step.action == 'fill' and (element.input_type in {'text', 'password', 'email', 'search'} or element.role == 'textbox'):
                    bonus += 0.2
                if element.containerish:
                    bonus -= 1.0
                bonus -= wrong_penalty
                candidate.score = round(candidate.score + bonus, 4)
                candidate.reason = (
                    f"{candidate.reason}; overlap={overlap}; page_boost={page_boost}; "
                    f"name_bonus={round(name_bonus, 2)}; href_bonus={round(href_bonus, 2)}; wrong_penalty={round(wrong_penalty, 2)}"
                )
                ranked.append(candidate)

    ranked.sort(key=lambda item: item.score, reverse=True)
    deduped: list[LocatorCandidate] = []
    seen = set()
    for item in ranked:
        fingerprint = (item.strategy, item.locator, item.page_url)
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        deduped.append(item)
        if len(deduped) >= top_k:
            break
    return deduped
