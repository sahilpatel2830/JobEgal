from pydantic import BaseModel, Field, PositiveInt, model_validator


class VerificationPolicy(BaseModel):
    model_config = {"extra": "forbid"}
    weights: dict[str, int] = {
        "ownership": 25,
        "authority": 20,
        "listing": 20,
        "application": 25,
        "fresh": 10,
    }
    active_days: PositiveInt = 3
    unknown_days: PositiveInt = 1
    fresh_days: PositiveInt = 7
    retry_hours: dict[str, PositiveInt] = {"default": 24}
    absences: int = Field(2, ge=2)
    probable: float = 0.8
    possible: float = 0.52
    secondary_hosts: list[str] = []

    @model_validator(mode="after")
    def validate_policy(self):
        if (
            set(self.weights)
            != {"ownership", "authority", "listing", "application", "fresh"}
            or min(self.weights.values()) < 0
            or sum(self.weights.values()) != 100
            or not 0 < self.possible < self.probable <= 1
        ):
            raise ValueError("Invalid thresholds or weights")
        return self
