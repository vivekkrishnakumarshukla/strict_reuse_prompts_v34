from __future__ import annotations


def summarize_coverage(decisions) -> dict:
    decisions = list(decisions)
    total = len(decisions)
    reuse = sum(1 for item in decisions if item.decision_type == 'reuse')
    patched = sum(1 for item in decisions if item.decision_type == 'patch_or_create')
    unmapped = sum(1 for item in decisions if getattr(item, 'is_unmapped', False))
    return {
        'total_steps': total,
        'reused_steps': reuse,
        'patched_or_created_steps': patched,
        'unmapped_steps': unmapped,
        'coverage_percent': round(((total - unmapped) / total) * 100, 2) if total else 0.0,
    }
