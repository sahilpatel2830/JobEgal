"""Planned interface only."""

from typing import Protocol


class Recovery(Protocol):
    async def load(self, run_key: str) -> str | None: ...
    async def save(self, run_key: str, cursor: str) -> None: ...
