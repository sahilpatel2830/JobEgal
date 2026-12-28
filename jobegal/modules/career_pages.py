"""Planned interface only."""

from typing import Protocol

from jobegal.contracts import EmployerLead


class CareerPages(Protocol):
    async def find(self, lead: EmployerLead) -> list[str]: ...
