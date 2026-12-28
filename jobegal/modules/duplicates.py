"""Planned interface only."""

from typing import Protocol

from jobegal.contracts import Opening


class Duplicates(Protocol):
    async def find_existing(self, company_id: int, opening: Opening) -> int | None: ...
