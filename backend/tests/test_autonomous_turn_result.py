"""Finite native result validation and checked-in schema/sample consistency."""

import json
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from milo_home.autonomous_turn_result import (
    AUTONOMOUS_OUTPUT_SCHEMA,
    LEGACY_OUTPUT_SCHEMA,
    AutonomousTurnResult,
    AutonomousTurnResultV2,
    parse_result,
)

ROOT = Path(__file__).resolve().parents[2]


def sample():
    return json.loads((ROOT / "examples/autonomous-turn-result.json").read_text())


def test_actual_result_schema_and_rest_sample_are_reproducible():
    assert (
        json.loads((ROOT / "contracts/autonomous-turn-result.schema.json").read_text())
        == AUTONOMOUS_OUTPUT_SCHEMA
    )
    result = AutonomousTurnResultV2.model_validate(sample())
    assert result.choice == "rest" and result.next_check_at is None
    assert result.model_dump(mode="json") == sample()


@pytest.mark.parametrize("change", [{"version": True}, {"version": 1}, {"receipt": "  "}])
def test_result_cannot_silently_coerce_version_or_blank_receipt(change):
    with pytest.raises(ValidationError):
        AutonomousTurnResultV2.model_validate(sample() | change)


def test_original_v1_schema_and_encoding_remain_exact_for_save_only_recovery():
    old = {key: value for key, value in sample().items() if key not in {"files", "actions"}}
    old["version"] = 1
    encoded = AutonomousTurnResult.model_validate(old).model_dump_json()
    assert parse_result(encoded, version=1).model_dump_json() == encoded
    assert (
        json.loads((ROOT / "contracts/autonomous-turn-result-v1.schema.json").read_text())
        == LEGACY_OUTPUT_SCHEMA
    )
    with pytest.raises(ValueError, match="version differs"):
        parse_result(encoded, version=2)


def test_existing_activity_cannot_redirect_and_recovery_uses_original_completed_time():
    identity = str(uuid4())
    result = AutonomousTurnResultV2.model_validate(sample() | {"next_check_at": 200})
    opportunity = {"source": "activity", "activity_id": identity}
    result.require_scope(opportunity, 100)
    with pytest.raises(ValueError, match="original completion"):
        result.require_scope(opportunity, 200)
    chosen = {
        "id": str(uuid4()),
        "title": "实际想法",
        "summary": "合成",
        "description": "不转向原活动",
    }
    result = AutonomousTurnResultV2.model_validate(sample() | {"intention": chosen})
    with pytest.raises(ValueError, match="redirected"):
        result.require_scope(opportunity, 100)


def test_free_choice_continuation_requires_an_actual_intention():
    result = AutonomousTurnResultV2.model_validate(sample() | {"choice": "continue"})
    with pytest.raises(ValueError, match="real chosen intention"):
        result.require_scope({"source": "free_choice", "activity_id": None}, 100)
