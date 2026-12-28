from pydantic import BaseModel, Field, model_validator

WEIGHTS = {
    "hiring": 25,
    "technology": 20,
    "geography": 20,
    "team": 15,
    "growth": 10,
    "freshness": 10,
}
RELIABILITY = {
    "official": 100,
    "government": 90,
    "partner": 80,
    "publication": 70,
    "directory": 45,
    "other": 30,
}


class TechnologyWeights(BaseModel):
    """Percent of the overall technology factor for each strength of match."""

    model_config = {"extra": "forbid"}
    primary: int = 100
    supporting: int = 60
    general: int = 25

    @model_validator(mode="after")
    def validate_order(self):
        if not 100 >= self.primary > self.supporting > self.general >= 0:
            raise ValueError(
                "Technology percentages must decrease from primary to general within 0–100"
            )
        return self


class Policy(BaseModel):
    technology_weights: TechnologyWeights = Field(default_factory=TechnologyWeights)
    corroborated_cap: int = Field(default=75, ge=0, lt=100)
    model_config = {"extra": "forbid"}
    weights: dict[str, int] = Field(default_factory=lambda: WEIGHTS.copy())
    reliability: dict[str, int] = Field(default_factory=lambda: RELIABILITY.copy())
    thresholds: tuple[int, int, int] = (80, 60, 40)
    fresh_days: int = Field(default=90, gt=0)
    expire_days: int = Field(default=365, gt=0)
    trusted_hosts: dict[str, str] = {}

    @model_validator(mode="after")
    def validate_policy(self):
        if (
            self.weights.keys() != WEIGHTS.keys()
            or sum(self.weights.values()) != 100
            or min(self.weights.values()) < 0
        ):
            raise ValueError("Use all six nonnegative weights totaling 100")
        if self.reliability.keys() != RELIABILITY.keys() or any(
            not 0 <= n <= 100 for n in self.reliability.values()
        ):
            raise ValueError("Provide all source reliability percentages")
        if any(
            t not in RELIABILITY or t == "official" for t in self.trusted_hosts.values()
        ):
            raise ValueError("Only third-party source tiers can be assigned")
        a, b, c = self.thresholds
        if not 100 >= a > b > c > 0 or self.expire_days <= self.fresh_days:
            raise ValueError("Invalid priority or review thresholds")
        return self
