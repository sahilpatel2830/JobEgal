from decimal import Decimal
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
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
