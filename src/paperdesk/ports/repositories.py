from __future__ import annotations

from abc import ABC, abstractmethod

from ..domain.models import Annotation, BlockTranslation, Document, Folder, ReadingItem


class DocumentRepository(ABC):
    @abstractmethod
    def add(self, document: Document) -> Document: ...

    @abstractmethod
    def get(self, doc_id: str) -> Document | None: ...

    @abstractmethod
    def find_by_sha256(self, digest: str) -> Document | None: ...

    @abstractmethod
    def list(self) -> list[Document]: ...

    @abstractmethod
    def update(self, document: Document) -> None:
        """Write the document's details. Reading state (last_page, status, starred, tags) is left as stored."""

    @abstractmethod
    def set_fields(self, doc_id: str, **fields) -> None:
        """Change reading state only: any of last_page, status, starred, tags."""

    @abstractmethod
    def delete(self, doc_id: str) -> None: ...

    @abstractmethod
    def move_all(self, from_folder: str, to_folder: str | None) -> None: ...


class FolderRepository(ABC):
    @abstractmethod
    def add(self, folder: Folder) -> None: ...

    @abstractmethod
    def get(self, folder_id: str) -> Folder | None: ...

    @abstractmethod
    def list(self) -> list[Folder]: ...

    @abstractmethod
    def update(self, folder: Folder) -> None: ...

    @abstractmethod
    def delete(self, folder_id: str) -> None: ...


class ReadingListRepository(ABC):
    @abstractmethod
    def add(self, item: ReadingItem) -> None: ...

    @abstractmethod
    def get(self, item_id: str) -> ReadingItem | None: ...

    @abstractmethod
    def list(self) -> list[ReadingItem]: ...

    @abstractmethod
    def update(self, item: ReadingItem) -> None: ...

    @abstractmethod
    def delete(self, item_id: str) -> None: ...


class PageTextRepository(ABC):
    """Plain text per page, extracted once by the viewer. Used by search, summaries and the MCP server."""

    @abstractmethod
    def replace(self, doc_id: str, pages: list[str]) -> None: ...

    @abstractmethod
    def read(self, doc_id: str, first: int, last: int) -> list[tuple[int, str]]:
        """Return (page_number, text) for 1-based inclusive page numbers."""

    @abstractmethod
    def search(self, query: str, limit: int, per_paper: int) -> list[tuple[str, int, str]]:
        """Return (doc_id, page_number, snippet): at most per_paper pages of one paper."""


class AnnotationRepository(ABC):
    @abstractmethod
    def add(self, annotation: Annotation) -> None: ...

    @abstractmethod
    def get(self, annotation_id: str) -> Annotation | None: ...

    @abstractmethod
    def list(self, doc_id: str) -> list[Annotation]: ...

    @abstractmethod
    def update(self, annotation: Annotation) -> None: ...

    @abstractmethod
    def delete(self, annotation_id: str) -> None: ...


class TranslationRepository(ABC):
    @abstractmethod
    def list(self, doc_id: str, language: str) -> list[BlockTranslation]: ...

    @abstractmethod
    def put(self, translation: BlockTranslation) -> None: ...


class CompletionCache(ABC):
    @abstractmethod
    def get(self, key: str) -> str | None: ...

    @abstractmethod
    def put(self, key: str, text: str) -> None: ...


class ConversationRepository(ABC):
    """AI chat turns per paper, stored as opaque JSON-ready dicts (the UI owns their shape)."""

    @abstractmethod
    def get(self, doc_id: str) -> list[dict]: ...

    @abstractmethod
    def put(self, doc_id: str, turns: list[dict], updated_at: str, *, only_missing: bool = False) -> None: ...

    @abstractmethod
    def delete(self, doc_id: str) -> None: ...


class GlossaryRepository(ABC):
    """Fixed renderings of terms, one list per translation language."""

    @abstractmethod
    def list(self, language: str) -> list[tuple[str, str]]: ...

    @abstractmethod
    def replace(self, language: str, entries: list[tuple[str, str]]) -> None: ...


class PreferenceRepository(ABC):
    """Small UI preferences (theme, panel state, ...) as key -> JSON value."""

    @abstractmethod
    def all(self) -> dict: ...

    @abstractmethod
    def put_many(self, values: dict, *, only_missing: bool = False) -> None: ...
