"""Planned interface only."""

from typing import Protocol

from jobegal.contracts import EmployerLead, SearchProfile


class TechnologyDiscovery(Protocol):
    async def discover(self, profile: SearchProfile) -> list[EmployerLead]: ...
