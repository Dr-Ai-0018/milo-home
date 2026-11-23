"""Private activity results and content associations, separate from task ownership."""

from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from .interaction_timing import Epoch, InteractionModel, Revision


class AutonomousReceiptView(InteractionModel):
    attempt_id: UUID
    state: Literal["available", "pending", "unavailable"]
    text: str | None = Field(max_length=8000)
    choice: Literal["continue", "defer", "rest", "finish", "set_aside"] | None
    goal_completed: bool | None
    next_check_at: Epoch | None

    @model_validator(mode="after")
    def actual_receipt(self):
        if self.state == "available":
            if self.text is None or not self.text.strip():
                raise ValueError("An available receipt needs readable text")
        elif any(
            value is not None
            for value in (self.text, self.choice, self.goal_completed, self.next_check_at)
        ):
            raise ValueError("Missing receipts cannot invent a choice or result")
        return self


class AutonomousFileView(InteractionModel):
    id: UUID
    filename: str = Field(min_length=1, max_length=160)
    size_bytes: int = Field(ge=0, strict=True)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class AutonomousFilePage(InteractionModel):
    attempt_id: UUID
    state: Literal["none", "pending", "available", "unavailable"]
    files: list[AutonomousFileView] = Field(max_length=16)

    @model_validator(mode="after")
    def explicit_files(self):
        if (self.state == "available") != bool(self.files):
            raise ValueError("Only available files carry a sealed file list")
        if len({item.id for item in self.files}) != len(self.files):
            raise ValueError("Duplicate sealed file identities")
        return self


class AutonomousArchiveInput(InteractionModel):
    # null selects all sealed files, an explicit list selects only those identities.
    file_ids: list[UUID] | None = Field(min_length=1, max_length=16)

    @field_validator("file_ids")
    @classmethod
    def distinct_ids(cls, value):
        if value is not None and len(set(value)) != len(value):
            raise ValueError("Duplicate archive file identities")
        return value


class AutonomousPublicationView(InteractionModel):
    action_id: UUID
    kind: Literal["note", "work"]
    state: Literal["draft", "published", "withdrawn", "failed", "needs_reconciliation"]
    content_id: UUID | None
    revision: Revision | None
    updated_at: Epoch
    file_ids: list[UUID] = Field(max_length=16)

    @model_validator(mode="after")
    def content_identity(self):
        if self.state in {"draft", "published", "withdrawn"}:
            if self.content_id is None or self.revision is None:
                raise ValueError("Saved content needs its exact identity and revision")
        if len(set(self.file_ids)) != len(self.file_ids):
            raise ValueError("Duplicate publication file identities")
        return self


class AutonomousPublicationPage(InteractionModel):
    attempt_id: UUID
    publications: list[AutonomousPublicationView] = Field(max_length=16)
