import json
import unittest

from paperdesk.domain.errors import InvalidInput, NotFound
from paperdesk.domain.models import PaperMetadata
from paperdesk.infrastructure.scholarly import OpenAlexIndex
from paperdesk.ports.downloads import FileDownloader
from paperdesk.ports.scholarly import ScholarlyIndex
from paperdesk.services.fetch import downloadable, parse_identifier

from .helpers import build_app, make_pdf


class Index(ScholarlyIndex):
    """Answers by DOI or arXiv number from a fixed table."""

    def __init__(self, papers):
        self.papers = papers

    def lookup(self, *, title, arxiv_id="", doi="", year=""):
        return self.papers.get(arxiv_id or doi or title)


class Downloads(FileDownloader):
    def __init__(self, pages):
        self.pages, self.urls, self.checked = pages, [], set()

    def download(self, url, *, max_bytes, timeout, public_only=False):
        self.urls.append(url)
        if public_only:
            self.checked.add(url)
        return self.pages[url]


class IdentifierTests(unittest.TestCase):
    def test_what_users_paste(self):
        for text, expected in [("2401.12345", ("arxiv", "2401.12345")), ("arXiv:2401.12345v3", ("arxiv", "2401.12345")),
                               ("https://arxiv.org/abs/1706.03762v7", ("arxiv", "1706.03762")),
                               ("arxiv.org/pdf/1706.03762v1.pdf", ("arxiv", "1706.03762")),
                               ("10.1145/3442188.3445922", ("doi", "10.1145/3442188.3445922")),
                               ("https://doi.org/10.48550/arXiv.1706.03762", ("doi", "10.48550/arXiv.1706.03762")),
                               ("doi: 10.1000/xyz123.", ("doi", "10.1000/xyz123"))]:
            self.assertEqual(parse_identifier(text), expected, text)
        for text in ("", "attention is all you need", "hep-th/9901001", "https://example.com/paper.pdf"):
            with self.assertRaises(InvalidInput):
                parse_identifier(text)

    def test_only_web_addresses_are_downloaded(self):
        self.assertTrue(downloadable("https://publisher.org/paper.pdf"))
        for url in ("file:///etc/passwd", "http://127.0.0.1:47615/api/library", "http://localhost/x.pdf", "ftp://a/b.pdf", ""):
            self.assertFalse(downloadable(url), url)

    def test_downloads_never_reach_this_computer_or_the_local_network(self):
        from paperdesk.infrastructure.downloads import UrllibDownloader, public_host
        for url in ("http://127.0.0.2/x.pdf", "http://[::ffff:127.0.0.1]/x.pdf", "http://10.0.0.5/x.pdf",
                    "http://192.168.1.1/x.pdf", "http://169.254.169.254/latest", "http://[::1]/x.pdf"):
            self.assertFalse(public_host(url), url)
            with self.assertRaises(InvalidInput):
                UrllibDownloader().download(url, max_bytes=10, timeout=1, public_only=True)
        self.assertTrue(public_host("https://8.8.8.8/x.pdf"))
        # A proxy in fake-IP mode (Clash, Surge) answers every name from 198.18.0.0/15: still the public web.
        self.assertTrue(public_host("http://198.18.0.23/x.pdf"))
        self.assertTrue(public_host("http://[fdfe:dcba:9876::1]/x.pdf"))
        self.assertFalse(public_host("http://[fd12:3456::1]/x.pdf"))  # another unique-local network

    def test_offline_is_not_reported_as_missing(self):
        from paperdesk.domain.errors import ProviderUnavailable
        from paperdesk.services.fetch import PaperFetchService

        class Offline(ScholarlyIndex):
            def lookup(self, **kwargs):
                raise ProviderUnavailable("offline")
        with self.assertRaises(ProviderUnavailable):
            PaperFetchService(None, None, [Offline()]).locate(doi="10.1234/x")

        class NoMatch(ScholarlyIndex):  # arXiv knows no journal DOI, and asks nobody to say so
            def lookup(self, **kwargs):
                return None
        with self.assertRaises(ProviderUnavailable):  # one index failed and nothing was found: still offline
            PaperFetchService(None, None, [NoMatch(), Offline()]).locate(doi="10.1234/x")

    def test_openalex_tells_offline_from_an_unknown_doi(self):
        from paperdesk.domain.errors import ProviderUnavailable

        class Network(FileDownloader):
            def __init__(self, error):
                self.error = error

            def download(self, url, *, max_bytes, timeout, public_only=False):
                raise self.error
        with self.assertRaises(ProviderUnavailable):
            OpenAlexIndex(Network(ProviderUnavailable("offline"))).lookup(title="", doi="10.1234/x")
        self.assertIsNone(OpenAlexIndex(Network(InvalidInput("HTTP 404"))).lookup(title="", doi="10.1234/x"))

    def test_openalex_reads_the_open_access_pdf(self):
        work = {"display_name": "T", "doi": "https://doi.org/10.1/x", "best_oa_location": {"pdf_url": "https://oa.org/t.pdf"}}
        self.assertEqual(OpenAlexIndex(None)._work(work).pdf_url, "https://oa.org/t.pdf")
        work = {"display_name": "T", "locations": [{"pdf_url": None}, {"pdf_url": "https://repo.org/t.pdf"}]}
        self.assertEqual(OpenAlexIndex(None)._work(work).pdf_url, "https://repo.org/t.pdf")


class FetchTests(unittest.TestCase):
    PAPERS = {
        "1706.03762": PaperMetadata(title="Attention Is All You Need", abstract="", authors="Ashish Vaswani, Noam Shazeer",
                                    year="2017", source="arxiv", arxiv_id="1706.03762"),
        "10.1234/open": PaperMetadata(title="An Open Paper", abstract="", authors="Ada Lovelace", year="2020", venue="Journal",
                                   source="openalex", doi="10.1234/open", pdf_url="https://oa.org/open.pdf"),
        "10.1234/landing": PaperMetadata(title="Behind a Landing Page", abstract="", source="openalex", doi="10.1234/landing",
                                      pdf_url="https://publisher.org/landing"),
        "10.1234/closed": PaperMetadata(title="A Closed Paper", abstract="", source="openalex", doi="10.1234/closed"),
        "10.1234/local": PaperMetadata(title="Odd Record", abstract="", source="openalex", doi="10.1234/local",
                                    pdf_url="http://127.0.0.1:47615/api/library"),
    }

    def setUp(self):
        self.downloads = Downloads({"https://arxiv.org/pdf/1706.03762": make_pdf(["Attention"]),
                                    "https://oa.org/open.pdf": make_pdf(["Open"]),
                                    "https://publisher.org/landing": b"<!doctype html><title>Sign in</title>"})
        self.app, self.tmp = build_app(scholarly=Index(self.PAPERS), downloader=self.downloads)

    def tearDown(self):
        self.tmp.cleanup()

    def test_arxiv_number_adds_the_paper_with_its_details(self):
        folder = self.app.folders.create("NLP")
        document, created = self.app.fetcher.import_identifier("arXiv:1706.03762v7", folder.id)
        self.assertTrue(created)
        self.assertEqual((document.title, document.year, document.folder_id), ("Attention Is All You Need", "2017", folder.id))
        self.assertIsNotNone(document.info_checked_at)  # no second lookup in the background
        self.assertNotIn("https://arxiv.org/pdf/1706.03762", self.downloads.checked)  # the app's own arXiv link: as before
        again, created_again = self.app.fetcher.import_identifier("https://arxiv.org/abs/1706.03762")
        self.assertEqual((again.id, created_again), (document.id, False))

    def test_doi_uses_the_open_access_copy(self):
        document, _ = self.app.fetcher.import_identifier("https://doi.org/10.1234/open")
        self.assertEqual((document.title, document.doi), ("An Open Paper", "10.1234/open"))
        self.assertIn("https://oa.org/open.pdf", self.downloads.urls)
        self.assertIn("https://oa.org/open.pdf", self.downloads.checked)  # an index's link: checked before downloading

    def test_failures_say_what_to_do(self):
        with self.assertRaises(InvalidInput):  # a sign-in page instead of the PDF
            self.app.fetcher.import_identifier("10.1234/landing")
        with self.assertRaises(NotFound):  # no public copy
            self.app.fetcher.import_identifier("10.1234/closed")
        with self.assertRaises(NotFound):  # a link to this computer is never followed
            self.app.fetcher.import_identifier("10.1234/local")
        with self.assertRaises(NotFound):  # unknown number
            self.app.fetcher.import_identifier("10.1234/unknown")
        self.assertNotIn("http://127.0.0.1:47615/api/library", self.downloads.urls)
        self.assertEqual(self.app.library.list(), [])

    def test_reading_list_item_with_only_a_doi_gets_its_open_access_pdf(self):
        item, _ = self.app.reading.add("Ada Lovelace. An Open Paper. Journal, 2020. doi:10.1234/open")
        linked, document = self.app.reading.fetch_pdf(item.id)
        self.assertTrue(linked.in_library)
        self.assertEqual(document.title, item.title)

    def test_api_route(self):
        from paperdesk.web.api import ApiController
        from paperdesk.web.http import Request, Router
        router = Router()
        ApiController(self.app).register(router)
        handler, params = router.resolve("POST", "/api/documents/by-identifier")
        body = json.dumps({"identifier": "1706.03762", "folder_id": None}).encode()
        response = handler(Request("POST", "/api/documents/by-identifier", {}, {}, body, params))
        self.assertEqual(response.status, 201)
        self.assertEqual(json.loads(response.body)["document"]["arxiv_id"], "1706.03762")
