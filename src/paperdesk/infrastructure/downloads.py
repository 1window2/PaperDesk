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


# Proxy tools in "fake-IP" mode (Clash, Surge, sing-box) answer every name with an address from a reserved range and
# carry the connection to the real host: the IPv4 benchmarking range, and with IPv6 on, the tools' default IPv6 ranges.
_FAKE_IP = (ipaddress.ip_network("198.18.0.0/15"), ipaddress.ip_network("fc00::/18"),
            ipaddress.ip_network("fdfe:dcba:9876::/64"))


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    return ip.is_global or any(ip.version == net.version and ip in net for net in _FAKE_IP)


def public_host(url: str) -> bool:
    """False when the URL's host is, or resolves to, this computer, the local network or another non-public address.
    Links from public indexes (OpenAlex) and their redirects must never reach the local machine or network.
    A name that does not resolve here (a proxy resolves it) is left to the connection itself."""
    host = urlsplit(url).hostname or ""
    if not host:
        return False
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, None)}
    except (socket.gaierror, UnicodeError, OSError):
        return True
    return all(_public(address) for address in addresses)


class _PublicRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not public_host(newurl):
            raise InvalidInput(_("내려받을 수 없는 주소예요."))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class UrllibDownloader(FileDownloader):
    def __init__(self) -> None:
        self._public_opener = urllib.request.build_opener(_PublicRedirects)

    def download(self, url: str, *, max_bytes: int, timeout: float, public_only: bool = False) -> bytes:
        # Only links someone else supplied are checked; the app's own requests (arXiv, OpenAlex) go out as they always did.
        if public_only and (urlsplit(url).scheme not in ("http", "https") or not public_host(url)):
            raise InvalidInput(_("내려받을 수 없는 주소예요."))
        request = urllib.request.Request(url, headers={"User-Agent": f"{APP_ID}/{__version__} (paper reader)"})
        try:
            with (self._public_opener.open if public_only else urllib.request.urlopen)(request, timeout=timeout) as response:
                data = response.read(max_bytes + 1)
        except urllib.error.HTTPError as error:
            raise InvalidInput(_("내려받지 못했어요 (HTTP {code}).", code=error.code)) from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise ProviderUnavailable(_("내려받지 못했어요: {reason}", reason=str(getattr(error, 'reason', error)))) from error
        if len(data) > max_bytes:
            raise InvalidInput(_("파일이 너무 커요."))
        return data

