from __future__ import annotations

import http.client
import ipaddress
import socket
import urllib.error
import urllib.request
from functools import partial
from urllib.parse import urlsplit

from .. import APP_ID, __version__
from ..domain.errors import InvalidInput, NotFound, ProviderUnavailable
from ..ports.downloads import FileDownloader
from ..i18n import _


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def _connect_public(address, timeout, source_address):
    candidates = socket.getaddrinfo(*address, type=socket.SOCK_STREAM)
    if not candidates or any(not _public(target[0]) for *_, target in candidates):
        raise InvalidInput(_("내려받을 수 없는 주소예요."))
    # Dial the validated socket address. Keep the original hostname on the HTTP
    # connection for the Host header, TLS SNI, and certificate verification.
    for family, kind, protocol, _canonical, target in candidates:
        sock = socket.socket(family, kind, protocol)
        try:
            sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(target)
            return sock
        except OSError as error:
            sock.close()
            last_error = error
    raise last_error


def _public_connection(connection_type, *args, **kwargs):
    connection = connection_type(*args, **kwargs)
    connection._create_connection = _connect_public
    return connection


class _PublicHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(partial(_public_connection, http.client.HTTPConnection), req)


class _PublicHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(partial(_public_connection, http.client.HTTPSConnection), req, context=self._context)


class _PublicRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme not in ("http", "https"):
            fp.close()
            raise InvalidInput(_("내려받을 수 없는 주소예요."))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class UrllibDownloader(FileDownloader):
    def __init__(self) -> None:
        # An ambient HTTP proxy can resolve the destination itself, outside this policy.
        self._public_opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _PublicHTTPHandler, _PublicHTTPSHandler, _PublicRedirects,
        )

    def download(self, url: str, *, max_bytes: int, timeout: float, public_only: bool = False) -> bytes:
        # Only links someone else supplied are checked; the app's own requests (arXiv, OpenAlex) go out as they always did.
        if public_only and urlsplit(url).scheme not in ("http", "https"):
            raise InvalidInput(_("내려받을 수 없는 주소예요."))
        request = urllib.request.Request(url, headers={"User-Agent": f"{APP_ID}/{__version__} (paper reader)"})
        try:
            with (self._public_opener.open if public_only else urllib.request.urlopen)(request, timeout=timeout) as response:
                data = response.read(max_bytes + 1)
        except urllib.error.HTTPError as error:
            error.close()
            message = _("내려받지 못했어요 (HTTP {code}).", code=error.code)
            if error.code == 404:
                raise NotFound(message) from error
            if error.code == 429 or 500 <= error.code < 600:
                raise ProviderUnavailable(message) from error
            raise InvalidInput(message) from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise ProviderUnavailable(_("내려받지 못했어요: {reason}", reason=str(getattr(error, 'reason', error)))) from error
        if len(data) > max_bytes:
            raise InvalidInput(_("파일이 너무 커요."))
        return data

