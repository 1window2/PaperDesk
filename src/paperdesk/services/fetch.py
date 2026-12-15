"""Add a paper by its arXiv number or DOI: the PDF comes from arXiv, else from an open-access copy OpenAlex knows of."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from urllib.parse import unquote, urlsplit

from ..domain.errors import InvalidInput, NotFound, ProviderUnavailable, ReaderError
from ..domain.models import Document, PaperMetadata
from ..i18n import _
from ..ports.downloads import FileDownloader
from ..ports.scholarly import ScholarlyIndex
from .library import MAX_PDF_BYTES, LibraryService

ARXIV = re.compile(r"(?:arxiv\s*:\s*|arxiv\.org/(?:abs|pdf)/)?(\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?", re.I)
DOI = re.compile(r"(?:doi\s*:\s*|(?:dx\.)?doi\.org/)?(10\.\d{4,9}/\S+)", re.I)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


def parse_identifier(text: str) -> tuple[str, str]:
    """('arxiv', '2401.12345') or ('doi', '10.1000/xyz') from what a user pastes: an id, 'arXiv:…', 'doi:…' or a link."""
    value = " ".join(str(text or "").split())
    if not value or len(value) > 500:
        raise InvalidInput(_("arXiv 번호나 DOI를 입력해 주세요."))
    found = ARXIV.fullmatch(value.removeprefix("https://").removeprefix("http://").removeprefix("www."))
    if found:
        return "arxiv", found.group(1)
    found = DOI.fullmatch(unquote(value.removeprefix("https://").removeprefix("http://")))
    if found:
        return "doi", found.group(1).rstrip(".,;)]")
    raise InvalidInput(_("arXiv 번호(예: 2401.12345)나 DOI(예: 10.1145/…)로 알아볼 수 없어요."))


def downloadable(url: str) -> bool:
    """An open-access link from a public index: web addresses only, never this computer by name. (The downloader also
    refuses any address, or redirect, that resolves to this computer or the local network.)"""
    parts = urlsplit(url or "")
    return parts.scheme in ("http", "https") and bool(parts.hostname) and parts.hostname.lower() not in LOCAL_HOSTS


class PaperFetchService:
    def __init__(self, library: LibraryService, downloader: FileDownloader, indexes: list[ScholarlyIndex]) -> None:
        self._library = library
        self._downloader = downloader
        self._indexes = indexes

    def _details(self, *, arxiv_id: str = "", doi: str = "", title: str = "") -> PaperMetadata | None:
        """The first index's answer, with an arXiv number or PDF link another index adds. A failing index falls through
        to the next; if nothing was found and an index failed, that is an error (offline), never "no such paper"."""
        found: PaperMetadata | None = None
        failed = False
        for index in self._indexes:
            try:
                item = index.lookup(title=title, arxiv_id=arxiv_id, doi=doi)
            except (ReaderError, ET.ParseError, ValueError):  # offline, rate limited or an unreadable reply
                failed = True
                continue
            if item is None or (doi and item.doi.casefold() != doi.casefold()):
                continue
            if found is None:
                found = item
            else:
                found = PaperMetadata(**{**found.to_dict(), "arxiv_id": found.arxiv_id or item.arxiv_id,
                                         "pdf_url": found.pdf_url or item.pdf_url, "doi": found.doi or item.doi})
            if found.arxiv_id and found.pdf_url:
                break
        if found is None and failed:
            raise ProviderUnavailable(_("논문 정보 서버에 연결하지 못했어요. 인터넷 연결을 확인해 주세요."))
        return found

    def locate(self, *, arxiv_id: str = "", doi: str = "", title: str = "",
               lookup: bool = True) -> tuple[str, PaperMetadata | None]:
        """Where to download the PDF from, and the paper's details if an index knew them.
        lookup=False: a known arXiv number needs no lookup (the caller already has the paper's details)."""
        if doi:
            arxiv_id = ""  # A saved arXiv number may have been inferred from the title.
        if not lookup and re.fullmatch(r"\d{4}\.\d{4,5}", arxiv_id or ""):
            return f"https://arxiv.org/pdf/{arxiv_id}", None
        details = self._details(arxiv_id=arxiv_id, doi=doi, title=title)
        arxiv_id = arxiv_id or (details.arxiv_id if details else "")
        if re.fullmatch(r"\d{4}\.\d{4,5}", arxiv_id or ""):
            return f"https://arxiv.org/pdf/{arxiv_id}", details
        if details and downloadable(details.pdf_url):
            return details.pdf_url, details
        if details is None:
            raise NotFound(_("이 번호의 논문을 찾지 못했어요. 인터넷 연결과 번호를 확인해 주세요."))
        raise NotFound(_("공개된 PDF를 찾지 못했어요. 출판사 사이트에서 받아 직접 추가해 주세요."))

    def download(self, url: str) -> bytes:
        # An arXiv link is the app's own; any other came from an index and must lead to a public web address.
        own = re.fullmatch(r"https://arxiv\.org/pdf/\d{4}\.\d{4,5}", url) is not None
        data = self._downloader.download(url, max_bytes=MAX_PDF_BYTES, timeout=90, public_only=not own)
        if not data.startswith(b"%PDF-"):
            raise InvalidInput(_("PDF 대신 웹페이지가 돌아왔어요. 출판사 사이트에서 받아 직접 추가해 주세요."))
        return data

    def import_identifier(self, identifier: str, folder_id: str | None = None) -> tuple[Document, bool]:
        kind, value = parse_identifier(identifier)
        url, details = self.locate(arxiv_id=value if kind == "arxiv" else "", doi=value if kind == "doi" else "")
        name = (details.arxiv_id if details and details.arxiv_id else value).replace("/", "_") + ".pdf"
        document, created = self._library.import_pdf(name, self.download(url), folder_id)
        if created and details is not None:
            document = self._library.set_info(document.id, details)  # title, authors, year, venue, DOI
        return document, created
