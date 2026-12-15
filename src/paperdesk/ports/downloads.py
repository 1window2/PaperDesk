from __future__ import annotations

from abc import ABC, abstractmethod


class FileDownloader(ABC):
    @abstractmethod
    def download(self, url: str, *, max_bytes: int, timeout: float, public_only: bool = False) -> bytes:
        """public_only: the URL came from someone else (an index's PDF link); refuse it, or a redirect, if it leads to
        this computer or the local network."""

