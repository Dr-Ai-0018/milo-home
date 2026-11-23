"""Explicit finite content commands from an activity's independent public copy."""

from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from .interaction_timing import InteractionModel
from .public_notes_models import PublicNoteInput
from .public_works_models import PublicWorkInput


class AutonomousContentAction(InteractionModel):
    action_id: UUID
    kind: Literal["note", "work"]
    operation: Literal["draft", "publish", "withdraw"]
    content_id: UUID
    expected_version: int = Field(ge=0, strict=True)
    revision: int = Field(ge=1, strict=True)
    note: PublicNoteInput | None
    work: PublicWorkInput | None
    file_ids: list[UUID] = Field(max_length=16)

    @model_validator(mode="after")
    def exact_action(self):
        if len(set(self.file_ids)) != len(self.file_ids):
            raise ValueError("Duplicate content file selections")
        if self.operation == "draft":
            if (self.note is not None) != (self.kind == "note"):
                raise ValueError("A draft needs its exact matching content copy")
            if (self.work is not None) != (self.kind == "work"):
                raise ValueError("A draft needs its exact matching content copy")
        elif self.note is not None or self.work is not None:
            raise ValueError("Publish and withdraw reference an exact saved revision")
        if self.kind == "note" and self.file_ids:
            raise ValueError("Notes do not import files")
        if self.work is not None:
            selected = set(self.work.files)
            if self.work.cover:
                selected.add(self.work.cover.asset_id)
            if selected != set(self.file_ids):
                raise ValueError("Work files must exactly match the explicit whitelist")
        return self
