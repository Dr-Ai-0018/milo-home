"""Private owner-visible audit records, never an execution or authorization API."""

import re
from pathlib import PurePosixPath
from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from .house_collectors import checked_unit
from .interaction_timing import Epoch
from .schemas import InputModel


class OperationTarget(InputModel):
    kind: Literal["unit", "container", "process", "path", "host"]
    name: str = Field(min_length=1, max_length=512)
    identity: str = Field(min_length=1, max_length=512)

    @field_validator("name", "identity")
    @classmethod
    def plain_text(cls, value):
        if value != value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("An exact target identity must be bounded plain text")
        return value

    @model_validator(mode="after")
    def exact_name(self):
        if self.kind == "unit":
            checked_unit(self.name, "(?:service|timer|socket)")
        elif self.kind == "container" and not re.fullmatch(r"[0-9a-f]{64}", self.name):
            raise ValueError("Container records require the complete immutable container ID")
        elif self.kind == "process" and not re.fullmatch(r"[1-9][0-9]{0,9}", self.name):
            raise ValueError("Process records require an exact numeric PID")
        elif self.kind == "path" and (
            not self.name.startswith("/")
            or str(PurePosixPath(self.name)) != self.name
            or ".." in PurePosixPath(self.name).parts
            or any(char in self.name for char in "*?[]")
        ):
            raise ValueError("File records require an exact canonical absolute path")
        return self


class OperationRecord(InputModel):
    version: Literal[1] = 1
    action_id: UUID
    event_id: UUID
    phase: Literal["before", "after", "waiting", "note"]
    action: Literal["observe", "restart", "isolate", "cleanup", "other"]
    target: OperationTarget
    summary: str = Field(min_length=1, max_length=2000)
    evidence: str = Field(min_length=1, max_length=2000)
    authorization: str = Field(min_length=1, max_length=2000)
    rollback: str = Field(min_length=1, max_length=2000)
    outcome: Literal["planned", "succeeded", "failed", "unknown", "waiting", "no_action"]

    @field_validator("summary", "evidence", "authorization", "rollback")
    @classmethod
    def readable(cls, value):
        if not value.strip() or "\x00" in value:
            raise ValueError("Audit fields must contain real, sanitized text")
        return value.strip()

    @model_validator(mode="after")
    def phase_outcome(self):
        allowed = {
            "before": {"planned"},
            "after": {"succeeded", "failed", "unknown"},
            "waiting": {"waiting"},
            "note": {"no_action"},
        }
        if self.outcome not in allowed[self.phase]:
            raise ValueError("An audit outcome must agree with its phase")
        if self.phase == "note" and self.action != "observe":
            raise ValueError("A no-action note cannot claim a modification")
        if self.action == "restart" and self.target.kind not in {"unit", "container"}:
            raise ValueError("A restart record must name one exact unit or container")
        return self


class OperationView(OperationRecord):
    sequence: int
    run_id: UUID
    incident_id: UUID
    recorded_at: Epoch
    published_at: Epoch
    origin: Literal["live", "local_log"]
    author: Literal["米洛"] = "米洛"


class OperationPage(InputModel):
    records: list[OperationView]
    next_before: int | None
    has_more: bool
