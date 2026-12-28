from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from jobegal.intelligence.policy import Policy
from jobegal.verification.policy import VerificationPolicy


class FreeGrant(BaseModel):
    """Manual account check, valid only for a dedicated non-billable quota."""

    account: str = Field(default="default", pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    period: Literal["daily", "monthly", "account"] = "monthly"
    daily_limit: int | None = Field(default=None, ge=0)
    monthly_limit: int | None = Field(default=None, ge=0)
    account_limit: int | None = Field(default=None, ge=0)
    confirmed_at: AwareDatetime
    expires_at: AwareDatetime
    hard_free_cap: Literal[True]
    available: int = Field(ge=0)
    max_credits: dict[str, int]
    price_usd: Decimal = Field(ge=0)


class Settings(BaseSettings):
    verification: VerificationPolicy = Field(default_factory=VerificationPolicy)
    intelligence: Policy = Field(default_factory=Policy)
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        env_ignore_empty=True,
        hide_input_in_errors=True,
    )
    jobegal_db: Path = Path("jobegal.sqlite3")
    paid_api_enabled: bool = False
    budget_usd: Decimal = Field(default=Decimal("0"), ge=0, allow_inf_nan=False)
    tinyfish_api_key: SecretStr | None = None
    firecrawl_api_key: SecretStr | None = None
    brave_search_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    tinysearch_enabled: bool = False
    tinyfetch_enabled: bool = False
    firecrawl_enabled: bool = False
    permitted_sites: list[str] = []
    vacancy_paths: dict[str, list[str]] = {}
    vacancy_browser: bool = False
    vacancy_workday: bool = False
    vacancy_workday_locations: dict[str, list[str]] = {}
    verified_aliases: dict[str, list[str]] = {}
    free_grants: dict[str, "FreeGrant"] = {}
