"""The user's glossary: how particular terms are always rendered in a translation language."""
from __future__ import annotations

import re

from ..domain.errors import InvalidInput
from ..i18n import _
from ..ports.repositories import GlossaryRepository

MAX_ENTRIES = 500
MAX_LENGTH = 100
MAX_IN_PROMPT = 40  # only terms that occur in the text are sent, and no more than this


def _clean(value) -> str:
    return " ".join(str(value or "").split())


class GlossaryService:
    def __init__(self, repository: GlossaryRepository) -> None:
        self._repository = repository

    def list(self, language: str) -> list[dict]:
        return [{"term": term, "translation": translation} for term, translation in self._repository.list(language)]

    def replace(self, language: str, entries) -> list[dict]:
        if not isinstance(entries, list) or len(entries) > MAX_ENTRIES:
            raise InvalidInput(_("용어집은 {n}개까지 저장할 수 있어요.", n=MAX_ENTRIES))
        clean, seen = [], set()
        for entry in entries:
            if not isinstance(entry, dict):
                raise InvalidInput(_("용어집 형식이 올바르지 않아요."))
            term, translation = _clean(entry.get("term")), _clean(entry.get("translation"))
            if not term or not translation:
                raise InvalidInput(_("용어와 번역어를 모두 적어 주세요: {term}", term=term or translation))
            if len(term) > MAX_LENGTH or len(translation) > MAX_LENGTH:
                raise InvalidInput(_("용어와 번역어는 {n}자 이하로 해 주세요.", n=MAX_LENGTH))
            if term.casefold() in seen:
                raise InvalidInput(_("같은 용어가 두 번 있어요: {term}", term=term))
            seen.add(term.casefold())
            clean.append((term, translation))
        self._repository.replace(language, clean)
        return self.list(language)

    def matching(self, language: str, text: str) -> list[tuple[str, str]]:
        """Entries whose term occurs in the text (ignoring case; Latin-script terms as whole words)."""
        if not text:
            return []
        found = []
        for term, translation in self._repository.list(language):
            edge = r"(?<![0-9A-Za-z])" if re.match(r"[0-9A-Za-z]", term) else ""
            tail = r"(?![0-9A-Za-z])" if re.search(r"[0-9A-Za-z]$", term) else ""
            if re.search(edge + re.escape(term) + tail, text, re.I):
                found.append((term, translation))
                if len(found) >= MAX_IN_PROMPT:
                    break
        return found
