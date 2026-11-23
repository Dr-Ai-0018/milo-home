"""Local management inputs, separate from the frozen account-facing HTTP shapes."""

from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from .autonomous_models import AutonomousPublicationPolicy
from .interaction_timing import Epoch, InteractionModel


class AutonomousPolicyInput(InteractionModel):
    purpose: str = Field(min_length=1, max_length=2000)
    enabled: bool = False
    starts_paused: bool = False
    workspace_id: UUID | None = None
    publication: AutonomousPublicationPolicy = Field(
        default_factory=lambda: AutonomousPublicationPolicy(mode="draft_only", kinds=[], sources=[])
    )

    @model_validator(mode="after")
    def registered_workspace(self):
        if not self.purpose.strip():
            raise ValueError("An activity scope must be explicit")
        if self.enabled and self.workspace_id is None:
            raise ValueError("Enabled activity requires an explicitly registered workspace")
        return self


class AutonomousActivityInput(InteractionModel):
    title: str = Field(min_length=1, max_length=120)
    summary: str = Field(min_length=1, max_length=500)
    description: str = Field(min_length=1, max_length=8000)
    state: Literal["planned", "set_aside", "completed", "closed"] = "planned"

    @model_validator(mode="after")
    def actual_intention(self):
        if any(not value.strip() for value in (self.title, self.summary, self.description)):
            raise ValueError("Activity text cannot be blank")
        return self


class AutonomousFirstOpportunity(InteractionModel):
    id: UUID
    due_at: Epoch
