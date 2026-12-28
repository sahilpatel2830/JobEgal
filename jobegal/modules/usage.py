"""Planned interface only."""

from typing import Protocol


class Usage(Protocol):
    async def reserve(
        self,
        run_key: str,
        request_key: str,
        provider: str,
        operation: str,
        max_cost_usd_micros: int,
    ) -> bool: ...
    async def settle(self, request_key: str, actual_cost_usd_micros: int) -> None: ...
