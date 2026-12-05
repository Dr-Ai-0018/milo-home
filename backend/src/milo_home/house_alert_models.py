"""Machine observations have their own identities, never a visitor's authorship."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import ConfigDict, Field, StrictBool, field_validator, model_validator

from .interaction_timing import Epoch, InteractionModel
from .schemas import InputModel

Slug = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,127}$")]


class AlertTarget(InputModel):
    source_id: Slug
    target_id: Slug


class AlertPolicy(InputModel):
    version: Literal[1] = 1
    owner_id: UUID
    conversation_id: UUID
    targets: list[AlertTarget] = Field(min_length=1, max_length=128)
    cooldown_seconds: int = Field(default=1800, strict=True, ge=60, le=86400)
    enabled: StrictBool = False
    wake_enabled: StrictBool = False

    @model_validator(mode="after")
    def distinct_targets(self):
        keys = [(item.source_id, item.target_id) for item in self.targets]
        if len(set(keys)) != len(keys):
            raise ValueError("Alert targets must be unique")
        if self.wake_enabled and not self.enabled:
            raise ValueError("Disabled alert intake cannot wake a consumer")
        return self


class AlertIntakeView(InputModel):
    request_id: UUID
    event_id: UUID | None
    outcome: Literal["recorded", "unchanged", "cooldown", "stale"]


class HouseAlertContext(InteractionModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1] = 1
    machine_id: UUID
    revision: int = Field(strict=True, ge=1)
    event_ids: tuple[UUID, ...] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def unique_events(self):
        if len(set(self.event_ids)) != len(self.event_ids):
            raise ValueError("Alert event identities must be unique")
        return self


class HouseAlertResult(InteractionModel):
    version: Literal[3]
    source: Literal["house_alerts"]
    event_ids: list[UUID] = Field(min_length=1, max_length=10)
    body: str | None = Field(max_length=4000)

    @field_validator("body")
    @classmethod
    def readable_body(cls, value):
        if value is not None and not value.strip():
            raise ValueError("A receipt must contain real text or be null")
        return value.strip() if value else None

    def require_scope(self, event_ids):
        expected = {UUID(str(value)) for value in event_ids}
        if not expected or set(self.event_ids) != expected or len(self.event_ids) != len(expected):
            raise ValueError("An alert receipt must cover exactly its frozen events")


HOUSE_OUTPUT_SCHEMA = HouseAlertResult.model_json_schema()


class AlertEventView(InputModel):
    id: UUID
    sequence: int
    incident_id: UUID
    sender: Literal["值守"] = "值守"
    source_id: str
    target_id: str
    condition: str
    state: Literal["normal", "attention", "critical", "unknown"]
    observed_at: Epoch
    first_seen_at: Epoch
    received_at: Epoch
    summary: str
    delivery_state: Literal["pending", "running", "completed", "blocked", "expired"]
    receipt: str | None


class AlertEventPage(InputModel):
    events: list[AlertEventView]
    next_before: int | None
    has_more: bool
    wake_enabled: bool


class AlertConversationView(InputModel):
    conversation_id: UUID | None
