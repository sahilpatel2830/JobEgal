"""Planned interface only."""

from typing import Protocol

from jobegal.contracts import EmployerLead, SearchProfile


class EmployeeDiscovery(Protocol):
    async def discover(
        self, profile: SearchProfile, public_signal_url: str
    ) -> list[EmployerLead]: ...
