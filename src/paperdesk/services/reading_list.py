from __future__ import annotations

import re
import uuid
from typing import Callable

from ..domain.errors import InvalidInput, NotFound, ReaderError
from ..domain.models import Document, ReadingItem, utcnow
from ..ports.downloads import FileDownloader
from ..ports.repositories import ReadingListRepository
from ..ports.scholarly import ScholarlyIndex
from .fetch import PaperFetchService
from .library import LibraryService
from .references import ReferenceParser, clean_citation
from ..i18n import _

MAX_CITATION = 2000


def _title_key(title: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", title.casefold())


class ReadingListService:
    """'읽어볼 논문': papers saved from citations, later turned into library PDFs."""

    def __init__(self, items: ReadingListRepository, library: LibraryService, downloader: FileDownloader, *,
                 parser: ReferenceParser | None = None, index: ScholarlyIndex | None = None, fetcher: "PaperFetchService | None" = None,
                 new_id: Callable[[], str] = lambda: uuid.uuid4().hex, clock: Callable[[], str] = utcnow) -> None:
        self._items = items
        self._library = library
        self._downloader = downloader
        self._parser = parser or ReferenceParser()
        self._index = index
        self._fetcher = fetcher
        self._new_id = new_id
        self._clock = clock

    def list(self) -> list[ReadingItem]:
        return self._items.list()

    def get(self, item_id: str) -> ReadingItem:
        item = self._items.get(item_id)
        if item is None:
            raise NotFound(_("읽어볼 논문을 찾지 못했어요."))
        return item

    def add(self, citation: str, *, source_doc_id: str | None = None, title: str = "") -> tuple[ReadingItem, bool]:
        """Return (item, created). The same paper saved twice (same arXiv id, DOI or title) returns the existing item."""
        text = clean_citation(citation)
        if len(text) < 8:
            raise InvalidInput(_("논문 정보가 너무 짧아요."))
        if len(text) > MAX_CITATION:
            raise InvalidInput(_("인용문이 너무 길어요. 한 논문만 선택해 주세요."))
        if source_doc_id:
            self._library.get(source_doc_id)
        parsed = self._parser.parse(text)
        clean_title = " ".join((title or parsed.title or text[:200]).split())[:300]
        for existing in self._items.list():
            same_id = (parsed.arxiv_id and existing.arxiv_id == parsed.arxiv_id) or (parsed.doi and existing.doi.lower() == parsed.doi.lower())
            if same_id or _title_key(existing.title) == _title_key(clean_title):
                return existing, False
        item = ReadingItem(
            id=self._new_id(), title=clean_title, citation=text, created_at=self._clock(), authors=parsed.authors,
            year=parsed.year, arxiv_id=parsed.arxiv_id, doi=parsed.doi, url=parsed.url, source_doc_id=source_doc_id,
        )
        self._items.add(item)
        return item, True

    def update(self, item_id: str, *, title: str | None = None, note: str | None = None) -> ReadingItem:
        item = self.get(item_id)
        changes = {}
        if title is not None:
            clean = " ".join(str(title).split())
            if not clean:
                raise InvalidInput(_("제목을 입력하세요."))
            changes["title"] = clean[:300]
        if note is not None:
            changes["note"] = str(note)[:4000]
        updated = ReadingItem(**{**item.__dict__, **changes})
        self._items.update(updated)
        return updated

    def remove(self, item_id: str) -> None:
        self.get(item_id)
        self._items.delete(item_id)

    def _default_folder(self, item: ReadingItem, folder_id: str | None) -> str | None:
        if folder_id is not None:
            return folder_id or None
        if item.source_doc_id:  # same topic as the paper that cited it
            try:
                return self._library.get(item.source_doc_id).folder_id
            except NotFound:
                return None
        return None

    def attach_pdf(self, item_id: str, filename: str, data: bytes, folder_id: str | None = None) -> tuple[ReadingItem, Document]:
        item = self.get(item_id)
        document, created = self._library.import_pdf(filename, data, self._default_folder(item, folder_id))
        if created and item.title:
            document = self._library.rename(document.id, item.title)
        linked = ReadingItem(**{**item.__dict__, "document_id": document.id})
        self._items.update(linked)
        return linked, document

    def find_arxiv(self, item_id: str) -> ReadingItem:
        """Fill in a missing arXiv id by an exact-title arXiv search."""
        item = self.get(item_id)
        if item.arxiv_id or self._index is None:
            return item
        try:
            found = self._index.lookup(title=item.title, doi=item.doi, year=item.year)
        except ReaderError:
            return item  # offline or rate limited: nothing found this time
        if found and found.arxiv_id:
            item = ReadingItem(**{**item.__dict__, "arxiv_id": found.arxiv_id})
            self._items.update(item)
        return item

    def fetch_pdf(self, item_id: str, folder_id: str | None = None) -> tuple[ReadingItem, Document]:
        """The PDF from arXiv (by its number, or one found by title), else an open-access copy found by DOI or title."""
        item = self.get(item_id)
        if self._fetcher is None:
            raise InvalidInput(_("PDF를 직접 추가해 주세요."))
        try:
            url, details = self._fetcher.locate(arxiv_id=item.arxiv_id, doi=item.doi, title=item.title, lookup=False)
        except NotFound:
            raise InvalidInput(_("공개된 PDF를 찾지 못했어요. PDF를 직접 추가해 주세요.")) from None
        found = re.search(r"arxiv\.org/pdf/(\d{4}\.\d{4,5})$", url)
        if found and not item.arxiv_id:
            item = ReadingItem(**{**item.__dict__, "arxiv_id": found.group(1)})
            self._items.update(item)
        name = (found.group(1) if found else (details.doi if details and details.doi else item.title[:80])).replace("/", "_") + ".pdf"
        return self.attach_pdf(item_id, name, self._fetcher.download(url), folder_id)

    fetch_arxiv_pdf = fetch_pdf  # the earlier name (the /arxiv route and older callers)

