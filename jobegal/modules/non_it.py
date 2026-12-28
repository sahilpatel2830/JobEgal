"""Planned interface only."""

from typing import Protocol

from jobegal.contracts import EmployerLead, SearchProfile


class NonItDiscovery(Protocol):
    async def discover(self, profile: SearchProfile) -> list[EmployerLead]: ...
