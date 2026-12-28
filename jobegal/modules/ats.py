"""Planned interface only."""

from typing import Protocol

from jobegal.contracts import Opening


class Ats(Protocol):
    async def list_jobs(self, career_url: str) -> list[Opening]: ...
