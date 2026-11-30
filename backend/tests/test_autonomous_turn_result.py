"""Finite native result validation and checked-in schema/sample consistency."""

import json
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from milo_home.autonomous_turn_result import (
    AUTONOMOUS_OUTPUT_SCHEMA,
    LEGACY_OUTPUT_SCHEMA,
    AutonomousTurnResult,
    AutonomousTurnResultV2,
    is_supported_result_schema,
    parse_result,
    request_result_schema,
    result_schema,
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


def test_strict_native_projection_keeps_canonical_contract_and_rejects_unknown_schema():
    original = deepcopy(AUTONOMOUS_OUTPUT_SCHEMA)
    wire = request_result_schema(2)
    pending = [wire]
    objects = 0
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            if value.get("type") == "object":
                objects += 1
                assert value["additionalProperties"] is False
                assert set(value["required"]) == set(value["properties"])
            assert "default" not in value
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    assert objects >= 6
    assert AUTONOMOUS_OUTPUT_SCHEMA == original == AutonomousTurnResultV2.model_json_schema()
    for version in (1, 2):
        assert is_supported_result_schema(result_schema(version), version)
        assert is_supported_result_schema(request_result_schema(version), version)
    changed = deepcopy(wire)
    changed["properties"].pop("receipt")
    assert not is_supported_result_schema(changed, 2)


def test_saved_content_without_optional_category_retains_its_original_defaults():
    old = sample()
    old["actions"] = [
        {
            "action_id": str(uuid4()),
            "kind": "note",
            "operation": "draft",
            "content_id": str(uuid4()),
            "expected_version": 0,
            "revision": 1,
            "note": {
                "title": "旧草稿",
                "summary": "原默认值",
                "body": "只核对保存格式，不产生公开内容。",
                "content_date": "2026-11-30",
            },
            "work": None,
            "file_ids": [],
        }
    ]
    parsed = parse_result(json.dumps(old), version=2)
    assert parsed.actions[0].note.category is None
    assert "category" not in result_schema(2)["$defs"]["PublicNoteInput"]["required"]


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
