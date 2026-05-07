from __future__ import annotations

from typing import Iterable

try:
    import tiktoken
except Exception:
    tiktoken = None

def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    if tiktoken is None:
        return max(1, len(text) // 4)
    try:
        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text))
    except Exception:
        return max(1, len(text) // 4)

def truncate_to_token_budget(lines: Iterable[str], max_tokens: int) -> list[str]:
    kept: list[str] = []
    running = 0
    for line in lines:
        tokens = estimate_tokens(line)
        if running + tokens > max_tokens:
            break
        kept.append(line)
        running += tokens
    return kept
