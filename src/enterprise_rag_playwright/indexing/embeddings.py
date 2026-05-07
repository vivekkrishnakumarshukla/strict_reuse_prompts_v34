from __future__ import annotations

from typing import Iterable, List

from enterprise_rag_playwright.models.domain import CodeChunk
from enterprise_rag_playwright.providers.base import LLMProvider

def embed_chunks(provider: LLMProvider, chunks: Iterable[CodeChunk], batch_size: int = 32) -> List[List[float]]:
    items = list(chunks)
    vectors: List[List[float]] = []
    for start in range(0, len(items), batch_size):
        batch = items[start : start + batch_size]
        vectors.extend(provider.embed_texts(chunk.text for chunk in batch))
    return vectors
