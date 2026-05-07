from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Iterable, List

class LLMProvider(ABC):
    @abstractmethod
    def complete_text(self, system_prompt: str, user_prompt: str, temperature: float = 0.0) -> str:
        raise NotImplementedError

    @abstractmethod
    def complete_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.0) -> Any:
        raise NotImplementedError

    @abstractmethod
    def embed_texts(self, texts: Iterable[str]) -> List[List[float]]:
        raise NotImplementedError
