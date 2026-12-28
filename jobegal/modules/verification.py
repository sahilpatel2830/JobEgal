"""Planned interface only."""

from typing import Protocol

from jobegal.contracts import Opening, Verification


class Verification(Protocol):
    async def verify(self, opening: Opening) -> Verification: ...
