"""Bounded facts from registered monitors; never commands or conversation targets."""

from typing import Annotated, Literal

from pydantic import Field, StrictFloat, StrictInt, field_validator, model_validator

from .schemas import InputModel

Slug = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]*$")]
MetricKey = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,47}$")]
MetricValue = StrictInt | Annotated[StrictFloat, Field(allow_inf_nan=False)]
ObservationState = Literal["normal", "attention", "critical", "unknown"]


class Observation(InputModel):
    version: int = Field(default=1, strict=True, ge=1, le=1)
    source_id: Slug = Field(max_length=64)
    source_version: int = Field(default=1, strict=True, ge=1, le=1)
    target_id: Slug = Field(max_length=128)
    condition: Slug = Field(max_length=64)
    state: ObservationState
    observed_at: int = Field(strict=True, ge=0, le=2**63 - 1)
    expires_at: int = Field(strict=True, ge=0, le=2**63 - 1)
    summary: str = Field(min_length=1, max_length=400)
    metrics: dict[MetricKey, MetricValue] = Field(default_factory=dict, max_length=16)

    @field_validator("summary")
    @classmethod
    def bounded_text(cls, value):
        value = value.strip()
        if not value or any(ord(character) < 32 or ord(character) == 127 for character in value):
            raise ValueError("Observation summary must be nonempty plain text")
        return value

    @model_validator(mode="after")
    def ordered_times(self):
        if self.expires_at < self.observed_at:
            raise ValueError("Observation expiry precedes its observation")
        return self
