from __future__ import annotations

from enterprise_rag_playwright.config import Settings
from enterprise_rag_playwright.providers.base import LLMProvider
from enterprise_rag_playwright.providers.responses_provider import ResponsesProvider

def build_provider(settings: Settings) -> LLMProvider:
    return ResponsesProvider(settings)
