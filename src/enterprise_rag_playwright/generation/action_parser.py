from __future__ import annotations

import re
from typing import List

from enterprise_rag_playwright.models.domain import StepAction
from enterprise_rag_playwright.providers.base import LLMProvider


def _rule_based_steps(text: str) -> list[str]:
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    steps: list[str] = []
    for line in lines:
        if re.match(r"^(test case|precondition|steps?)\s*:", line, flags=re.IGNORECASE):
            continue
        cleaned = re.sub(r"^\d+[\.\)]\s*", "", line.strip())
        cleaned = re.sub(r"^(given|when|then|and)\s+", "", cleaned, flags=re.IGNORECASE)
        if cleaned.startswith("- "):
            cleaned = cleaned[2:]
        if cleaned:
            steps.append(cleaned)
    return steps


def _extract_page_hint(step: str) -> str:
    lowered = step.lower()
    hints = [
        ('login', 'LoginPage'),
        ('dashboard', 'DashboardPage'),
        ('home', 'DashboardPage'),
        ('inventory', 'DashboardPage'),
        ('cart', 'CartPage'),
        ('checkout', 'CheckoutPage'),
        ('review', 'ReviewPage'),
        ('submission', 'SubmissionPage'),
        ('wizard', 'NewSubmissionWizardPage'),
        ('new submission', 'NewSubmissionWizardPage'),
    ]
    for token, page in hints:
        if token in lowered:
            return page
    return ''


def _strip_wrappers(value: str) -> str:
    text = (value or '').strip()
    if text.startswith('<') and text.endswith('>'):
        return text[1:-1].strip()
    return text


def _target_from_click(step: str) -> str:
    angle = re.search(r"<([^>]+)>", step)
    if angle:
        return angle.group(1).strip()
    quoted = re.search(r"['\"]([^'\"]+)['\"]", step)
    if quoted:
        return quoted.group(1).strip()
    target = re.sub(r"^(?:click|tap|press)\s+", "", step, flags=re.IGNORECASE).strip()
    target = re.sub(r"\b(?:button|link|tab)\b", "", target, flags=re.IGNORECASE).strip()
    return _strip_wrappers(target)


def _simple_action_guess(step: str) -> tuple[str, str, str, str]:
    lowered = step.lower()
    action = 'unknown'
    target = ''
    value = ''
    expected = ''
    if any(term in lowered for term in ['open ', 'navigate', 'go to', 'launch ', 'access the application', 'access application']):
        action = 'navigate'
        value = step
    elif any(term in lowered for term in ['enter ', 'type ', 'fill ']):
        action = 'fill'
    elif any(term in lowered for term in ['click ', 'tap ', 'press button', 'press ']):
        action = 'click'
    elif any(term in lowered for term in ['select ', 'choose ', 'pick ']):
        action = 'select'
    elif any(term in lowered for term in ['verify', 'assert', 'should see', 'should display', 'validate']):
        action = 'assert_text'
    elif any(term in lowered for term in ['check ', 'tick ']):
        action = 'check'
    elif any(term in lowered for term in ['uncheck ', 'untick ']):
        action = 'uncheck'

    fill_match = re.search(r"(?:enter|type|fill|set)\s+(.*?)\s+(?:as|with|into|to)\s+(.*)", step, flags=re.IGNORECASE)
    if fill_match:
        target, value = _strip_wrappers(fill_match.group(1).strip()), fill_match.group(2).strip()
    elif action == 'fill':
        target = _strip_wrappers(re.sub(r"^(?:enter|type|fill)\s+", "", step, flags=re.IGNORECASE))

    if action == 'click':
        target = _target_from_click(step)

    select_match = re.search(r"(?:select|choose|pick)\s+(.*?)\s+(?:by\s+(value|label|index)\s+)?(?:as|with|to)?\s*(.*)", step, flags=re.IGNORECASE)
    if select_match:
        target = _strip_wrappers(select_match.group(1).strip())
        mode = (select_match.group(2) or '').strip().lower()
        raw_value = (select_match.group(3) or '').strip()
        if mode and raw_value:
            value = f"{mode}:{raw_value}"
        else:
            value = raw_value
    elif action == 'select':
        target = _strip_wrappers(re.sub(r"^(?:select|choose)\s+", "", step, flags=re.IGNORECASE))

    verify_match = re.search(r"(?:verify|assert|validate)\s+(.*)", step, flags=re.IGNORECASE)
    if verify_match:
        expected = verify_match.group(1).strip()
        title_match = re.search(r"page title(?: is| should be)?\s+(.*)", expected, flags=re.IGNORECASE)
        if title_match:
            action = 'assert_text'
            target = 'page title'
            expected = title_match.group(1).strip()

    if action == 'fill' and any(term in lowered for term in ['date', 'datepicker', 'calendar', 'dob', 'birth date']):
        action = 'set_date'

    if action == 'navigate' and not value:
        value = step
    if not target and action in {'fill', 'click', 'select'}:
        target = step
    if action.startswith('assert') and not expected:
        expected = step
    return action, target, value, expected


def parse_functional_testcases(provider: LLMProvider, testcase_text: str) -> List[StepAction]:
    steps = _rule_based_steps(testcase_text)
    if not steps:
        return []
    parsed: list[StepAction] = []
    for idx, step in enumerate(steps, start=1):
        action, target, value, expected = _simple_action_guess(step)
        parsed.append(
            StepAction(
                index=idx,
                raw_text=step,
                action=action,
                target=target,
                value=value,
                expected=expected,
                page_hint=_extract_page_hint(step),
                data_key='',
            )
        )
    return parsed
