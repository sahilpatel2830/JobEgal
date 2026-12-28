"""Planned interface only."""

from typing import Protocol

from jobegal.contracts import Opening


class Extraction(Protocol):
    async def extract(self, source_url: str, html: str) -> list[Opening]: ...
