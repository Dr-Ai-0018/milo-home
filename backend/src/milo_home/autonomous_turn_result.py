"""Versioned native activity result; website delivery channels are a later projection."""

import json
from copy import deepcopy
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StrictBool, model_validator

from .autonomous_content_models import AutonomousContentAction
from .interaction_timing import Epoch, InteractionModel
from .work_attachment_source import MAX_TASK_BYTES, _display_name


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


class AutonomousResultFile(InteractionModel):
    id: UUID
    filename: str = Field(min_length=1, max_length=160)
    size_bytes: int = Field(ge=0, le=32 * 1024 * 1024, strict=True)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class AutonomousTurnResultV2(AutonomousTurnResult):
    version: Annotated[int, Field(strict=True, ge=2, le=2)]
    files: list[AutonomousResultFile] = Field(max_length=16)
    actions: list[AutonomousContentAction] = Field(max_length=16)

    @model_validator(mode="after")
    def explicit_selections(self):
        if len({item.id for item in self.files}) != len(self.files):
            raise ValueError("Duplicate activity file identities")
        names = [_display_name(item.filename) for item in self.files]
        if len(set(names)) != len(names):
            raise ValueError("Conflicting activity filenames")
        if sum(item.size_bytes for item in self.files) > MAX_TASK_BYTES:
            raise ValueError("Activity handoff exceeds the batch byte limit")
        if len({action.action_id for action in self.actions}) != len(self.actions):
            raise ValueError("Duplicate activity content action identities")
        return self


CURRENT_RESULT_VERSION = 2
LEGACY_OUTPUT_SCHEMA = AutonomousTurnResult.model_json_schema()
AUTONOMOUS_OUTPUT_SCHEMA = AutonomousTurnResultV2.model_json_schema()


def _strict_output_schema(original):
    """Require explicit wire values without changing the saved-result contract."""
    schema = deepcopy(original)
    pending = [schema]
    while pending:
        node = pending.pop()
        node.pop("default", None)
        properties = node.get("properties")
        if isinstance(properties, dict):
            node["required"] = list(properties)
            pending.extend(properties.values())
        pending.extend(node.get("$defs", {}).values())
        for keyword in ("anyOf", "oneOf", "allOf"):
            pending.extend(node.get(keyword, []))
        if isinstance(node.get("items"), dict):
            pending.append(node["items"])
    return schema


REQUEST_OUTPUT_SCHEMAS = {
    1: _strict_output_schema(LEGACY_OUTPUT_SCHEMA),
    2: _strict_output_schema(AUTONOMOUS_OUTPUT_SCHEMA),
}


def result_schema(version):
    return {1: LEGACY_OUTPUT_SCHEMA, 2: AUTONOMOUS_OUTPUT_SCHEMA}[version]


def request_result_schema(version):
    return REQUEST_OUTPUT_SCHEMAS[version]


def is_supported_result_schema(schema, version):
    # The immutable original intent selects its exact transport representation.
    # Older canonical requests remain readable; arbitrary mutations do not.
    return schema in (result_schema(version), request_result_schema(version))


def parse_result(encoded, *, version=None):
    value = json.loads(encoded)
    actual = value.get("version") if isinstance(value, dict) else None
    if type(actual) is not int or actual not in (1, 2) or (version and actual != version):
        raise ValueError("Activity result version differs from the original request")
    return {1: AutonomousTurnResult, 2: AutonomousTurnResultV2}[actual].model_validate(value)
