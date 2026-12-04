from __future__ import annotations

from abc import ABC, abstractmethod


class TranslationJobRepository(ABC):
    @abstractmethod
    def add(self, job: dict) -> dict: ...

    @abstractmethod
    def get(self, job_id: str) -> dict | None: ...

    @abstractmethod
    def list(self, doc_id: str | None = None) -> list[dict]: ...

    @abstractmethod
    def summaries(self, language: str) -> list[dict]:
        """id, doc_id, state, completed, total and error of every job in one language."""

    @abstractmethod
    def transition(self, job_id: str, before: tuple[str, ...], state: str, **changes) -> bool: ...
