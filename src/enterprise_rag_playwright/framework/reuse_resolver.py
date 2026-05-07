from __future__ import annotations

import re
from typing import List

from enterprise_rag_playwright.models.domain import MethodCandidate, SearchHit, StepAction

GENERIC_TARGET_WORDS = {"button", "input", "field", "page", "title", "link", "text", "option", "select", "checkbox", "next", "submit", "open", "click", "enter", "verify"}


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text or "")).strip().lower()


def _keywords(text: str) -> set[str]:
    normalized = _normalize(text)
    return {token for token in re.findall(r"[a-z0-9_+]+", normalized) if len(token) > 2}


def _target_phrase(step: StepAction) -> str:
    return _normalize(step.target or step.expected or "")


def resolve_reusable_methods(step: StepAction, manifest, retrieval_hits: List[SearchHit], top_k: int = 5) -> List[MethodCandidate]:
    step_terms = _keywords(" ".join([step.action, step.target, step.raw_text, step.expected, step.page_hint]))
    target_terms = _keywords(" ".join([step.target, step.expected]))
    strong_target_terms = {token for token in target_terms if token not in GENERIC_TARGET_WORDS} or target_terms
    hit_text = " ".join(hit.chunk.text for hit in retrieval_hits)
    hit_terms = _keywords(hit_text)
    target_phrase = _target_phrase(step)
    candidates: List[MethodCandidate] = []
    action_prefixes = {
        "fill": ("enter", "type", "fill", "set"),
        "click": ("click", "tap", "press"),
        "select": ("select", "choose"),
        "navigate": ("open", "navigate", "goto"),
        "assert_text": ("verify", "assert", "expect"),
        "assert_title": ("verify", "assert", "expect"),
        "wait": ("wait",),
        "check": ("check",),
        "uncheck": ("uncheck",),
    }
    for method in manifest.methods:
        method_text = " ".join([method.method_name] + method.comments + [method.class_name, method.body])
        method_terms = _keywords(method_text)
        lower_name = _normalize(method.method_name)
        overlap = len(step_terms & method_terms)
        target_overlap = len(strong_target_terms & method_terms)
        hit_overlap = len(method_terms & hit_terms)
        score = 0.0
        if any(lower_name.startswith(prefix) for prefix in action_prefixes.get(step.action, ())):
            score += 0.55
        if target_phrase and (target_phrase == lower_name or target_phrase in lower_name):
            score += 0.75
        if target_overlap:
            score += min(0.9, target_overlap * 0.35)
        score += min(0.12, overlap * 0.03)
        score += min(0.05, hit_overlap * 0.01)
        if step.page_hint and step.page_hint.lower() in method.class_name.lower():
            score += 0.35
        if step.action in {"click", "fill", "select", "check", "uncheck", "assert_text", "assert_title"}:
            if strong_target_terms and target_overlap == 0 and target_phrase and target_phrase not in lower_name:
                score -= 1.4
            if target_phrase and target_phrase not in lower_name and not any(token in lower_name for token in strong_target_terms):
                score -= 0.6
        if method.is_incomplete:
            score -= 0.12
        if score <= 0.15:
            continue
        candidates.append(
            MethodCandidate(
                page_name=method.class_name,
                method_name=method.method_name,
                file_path=method.file_path,
                score=round(score, 4),
                reason=f"method={method.method_name} overlap={overlap} target_overlap={target_overlap} hit_overlap={hit_overlap} incomplete={method.is_incomplete}",
                is_incomplete=method.is_incomplete,
            )
        )
    return sorted(candidates, key=lambda item: item.score, reverse=True)[:top_k]
