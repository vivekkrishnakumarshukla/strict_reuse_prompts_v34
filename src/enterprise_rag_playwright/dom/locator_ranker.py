from __future__ import annotations

from enterprise_rag_playwright.models.domain import DOMElement, LocatorCandidate


def _is_stable_css(selector: str) -> bool:
    if not selector:
        return False
    return selector.startswith('#') or '[data-' in selector or '[name=' in selector or '[href=' in selector


def rank_element_to_locators(element: DOMElement) -> list[LocatorCandidate]:
    candidates: list[LocatorCandidate] = []
    summary = element.to_dict()

    if element.preferred_xpath:
        xpath_score = 1.2 if element.xpath_match_count == 1 else 0.95
        candidates.append(
            LocatorCandidate(
                locator=f"xpath={element.preferred_xpath}",
                strategy='xpath',
                score=xpath_score,
                reason='Live DOM XPath extracted for the concrete element',
                element_text=element.text,
                page_url=element.url,
                element_summary=summary,
            )
        )
    if element.preferred_css and _is_stable_css(element.preferred_css):
        css_score = 0.9 if element.css_match_count == 1 else 0.72
        candidates.append(
            LocatorCandidate(
                locator=element.preferred_css,
                strategy='css',
                score=css_score,
                reason='Stable CSS extracted from live DOM',
                element_text=element.text,
                page_url=element.url,
                element_summary=summary,
            )
        )
    if element.xpath and element.xpath != element.preferred_xpath:
        candidates.append(
            LocatorCandidate(
                locator=f"xpath={element.xpath}",
                strategy='xpath_fallback',
                score=0.6,
                reason='Absolute XPath fallback for the same concrete element',
                element_text=element.text,
                page_url=element.url,
                element_summary=summary,
            )
        )
    return sorted(candidates, key=lambda item: item.score, reverse=True)
