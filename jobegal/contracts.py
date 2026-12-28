"""Values exchanged across planned module boundaries."""

from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class SearchProfile:
    locations: tuple[str, ...]
    skills: tuple[str, ...]
    experience_years: int


@dataclass(frozen=True)
class EmployerLead:
    name: str
    domain: str
    source_url: str
    channel: str


@dataclass(frozen=True)
class Opening:
    title: str
    location: str
    url: str
    source_url: str
    description: str


@dataclass(frozen=True)
class Verification:
    status: Literal["verified", "closed", "unverified"]
    evidence_url: str


@dataclass(frozen=True)
class Match:
    score: int
    rationale: str


class BraveSearch(Protocol):
    async def search(self, query: str, page: int) -> list[dict]: ...


class Gemini(Protocol):
    async def classify(self, public_evidence: str) -> str | None: ...
