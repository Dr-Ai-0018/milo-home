"""Versioned native activity result; website delivery channels are a later projection."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StrictBool, model_validator

from .interaction_timing import Epoch, InteractionModel


class AutonomousIntention(InteractionModel):
    id: UUID
    title: str = Field(min_length=1, max_length=120)
    summary: str = Field(min_length=1, max_length=500)
    description: str = Field(min_length=1, max_length=8000)


class AutonomousTurnResult(InteractionModel):
    version: Annotated[int, Field(strict=True, ge=1, le=1)]
    receipt: str = Field(min_length=1, max_length=4000)
    choice: Literal["continue", "defer", "rest", "finish", "set_aside"]
    goal_completed: StrictBool | None
    next_check_at: Epoch | None
    intention: AutonomousIntention | None

    @model_validator(mode="after")
    def actual_text(self):
        texts = [self.receipt]
        if self.intention is not None:
            texts.extend((self.intention.title, self.intention.summary, self.intention.description))
        if any(not text.strip() for text in texts):
            raise ValueError("Activity result text cannot be blank")
        return self

    def require_scope(self, opportunity, completed_at):
        if self.next_check_at is not None and self.next_check_at <= completed_at:
            raise ValueError("Next activity opportunity must be later than the original completion")
        if opportunity["activity_id"] is not None and self.intention is not None:
            if str(self.intention.id) != opportunity["activity_id"]:
                raise ValueError("An existing activity cannot be redirected to another identity")
        if (
            opportunity["source"] == "free_choice"
            and self.choice == "continue"
            and self.intention is None
        ):
            raise ValueError("Continuing a free choice requires a real chosen intention")


AUTONOMOUS_OUTPUT_SCHEMA = AutonomousTurnResult.model_json_schema()
