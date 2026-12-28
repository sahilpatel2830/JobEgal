"""Planned interface only."""

from typing import Protocol

from jobegal.contracts import Match, Opening


class CvMatching(Protocol):
    async def match(self, opening: Opening, cv_text: str) -> Match: ...
