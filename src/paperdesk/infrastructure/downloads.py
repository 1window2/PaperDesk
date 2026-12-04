from __future__ import annotations

import ipaddress
import socket
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from .. import APP_ID, __version__
from ..domain.errors import InvalidInput, ProviderUnavailable
from ..ports.downloads import FileDownloader
from ..i18n import _


def public_host(url: str) -> bool:
    """False when the URL's host is, or resolves to, this computer, the local network or another non-public address.
    Links come from public indexes (OpenAlex) and their redirects; they must never reach the local machine or network.
    A name that does not resolve here (a proxy resolves it) is left to the connection itself."""
    host = urlsplit(url).hostname or ""
    if not host:
        return False
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, None)}
    except (socket.gaierror, UnicodeError, OSError):
        return True
    return all(ipaddress.ip_address(address.split("%")[0]).is_global for address in addresses)


class _PublicRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not public_host(newurl):
            raise InvalidInput(_("내려받을 수 없는 주소예요."))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class UrllibDownloader(FileDownloader):
    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(_PublicRedirects)

    def download(self, url: str, *, max_bytes: int, timeout: float) -> bytes:
        if urlsplit(url).scheme not in ("http", "https") or not public_host(url):
            raise InvalidInput(_("내려받을 수 없는 주소예요."))
        request = urllib.request.Request(url, headers={"User-Agent": f"{APP_ID}/{__version__} (paper reader)"})
        try:
            with self._opener.open(request, timeout=timeout) as response:
                data = response.read(max_bytes + 1)
        except urllib.error.HTTPError as error:
            raise InvalidInput(_("내려받지 못했어요 (HTTP {code}).", code=error.code)) from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise ProviderUnavailable(_("내려받지 못했어요: {reason}", reason=str(getattr(error, 'reason', error)))) from error
        if len(data) > max_bytes:
            raise InvalidInput(_("파일이 너무 커요."))
        return data

