"""Public run preferences. Permissions, secrets and account grants stay in Settings."""

import os
import re
from typing import Literal

from pydantic import BaseModel, Field, NonNegativeInt, PositiveInt, model_validator

from jobegal.discovery.strategies import QUERIES
from jobegal.intelligence.classify import Document
from jobegal.matching.profiles import read_local
from jobegal.vacancies.plan import Record
from jobegal.verification.evidence import Document as Observation

STAGES = (
    "discovery",
    "intelligence",
    "vacancies",
    "verification",
    "deduplicate",
    "matching",
    "ranking",
    "report",
)
PROVIDERS = ("tinysearch", "tinyfetch", "firecrawl", "http", "browser")


class Strict(BaseModel):
    model_config = {
        "extra": "forbid",
        "hide_input_in_errors": True,
        "str_strip_whitespace": True,
    }


class Limits(Strict):
    api: NonNegativeInt | None = None
    http: NonNegativeInt | None = None
    seconds: PositiveInt | None = None


class Profile(Strict):
    countries: list[str] = []
    cities: list[str] = []
    remote: bool = False
    roles: list[str] = []
    years: int | None = Field(None, ge=0, le=100)
    industries: list[str] = []
    exclude: list[str] = []
    strategies: list[str] = list(QUERIES)
    providers: list[str] = []
    versions: list[PositiveInt] = []
    minimum: int = Field(0, ge=0, le=100)
    api: NonNegativeInt = 0
    http: NonNegativeInt = 0
    duration_policy: Literal["session"] = "session"
    seconds: PositiveInt = 600
    concurrency: Literal[1] = 1
    fresh_days: int = Field(7, ge=1, le=365)
    employers: PositiveInt = 100
    pages: PositiveInt = 200
    jobs: PositiveInt = 500
    cache: bool = True
    offline: bool = True
    format: Literal["csv", "json"] = "csv"
    limits: dict[str, Limits] = {}
    provider_limits: dict[str, NonNegativeInt] = {}

    @property
    def places(self):
        return (
            self.cities
            + (
                [f"Remote {country}" for country in self.countries]
                if self.remote
                else []
            )
            or self.countries
            or [""]
        )

    @model_validator(mode="after")
    def validate_profile(self):
        for items, allowed in [
            (self.strategies, QUERIES),
            (self.providers, PROVIDERS),
            (self.limits, STAGES),
            (self.provider_limits, ("tinyfish", "firecrawl")),
        ]:
            if set(items) - set(allowed) or len(items) != len(set(items)):
                raise ValueError("Invalid selection")
        if len(self.versions) != len(set(self.versions)) or not self.strategies:
            raise ValueError
        for items in (
            self.cities,
            self.countries,
            self.roles,
            self.industries,
            self.exclude,
        ):
            if len(items) > 50 or any(
                not re.search(r"\w", x)
                or len(x) > 100
                or not x.isprintable()
                or "://" in x
                for x in items
            ):
                raise ValueError
        return self


class Bundle(Strict):
    discovery: list[dict] = []
    intelligence: list[Document] = []
    vacancies: list[Record] = []
    verification: list[Observation] = []


def load(path=None, **overrides):
    path = path or os.getenv("JOBEGAL_PROFILE")
    p = Profile.model_validate_json(read_local(path)) if path else Profile()
    return Profile.model_validate(
        p.model_dump() | {k: v for k, v in overrides.items() if v is not None}
    )


def configure(cfg, p):
    if cfg.paid_api_enabled or cfg.budget_usd:
        raise ValueError("Zero budget required")
    enabled = [] if p.offline else p.providers
    return cfg.model_copy(
        update={
            **{
                k + "_enabled": getattr(cfg, k + "_enabled") and k in enabled
                for k in PROVIDERS[:3]
            },
            "vacancy_browser": cfg.vacancy_browser
            and "browser" in enabled
            and "http" in enabled,
            "vacancy_paths": cfg.vacancy_paths if "http" in enabled else {},
            "verification": cfg.verification.model_copy(
                update={"fresh_days": p.fresh_days}
            ),
        }
    )
