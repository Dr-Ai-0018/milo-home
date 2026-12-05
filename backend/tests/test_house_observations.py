import json

import pytest
from pydantic import ValidationError

from milo_home.house_observations import Observation
from milo_home.house_source_files import read_json


def payload(**changes):
    return {
        "source_id": "disk-guard",
        "target_id": "root-fs",
        "condition": "disk-pressure",
        "state": "attention",
        "observed_at": 100,
        "expires_at": 220,
        "summary": "磁盘空间需要留意",
        "metrics": {"used_percent": 78.5},
        **changes,
    }


def test_observation_json_roundtrip_preserves_monitor_target():
    original = Observation.model_validate(payload())
    assert Observation.model_validate_json(original.model_dump_json()) == original
    assert original.version == original.source_version == 1
    assert original.target_id == "root-fs"
    assert (
        Observation.model_validate(payload(metrics={"count": 10**1000})).metrics["count"]
        == 10**1000
    )


@pytest.mark.parametrize(
    "change",
    [
        {"source_id": "../private"},
        {"target_id": "thread:owner"},
        {"condition": "disk pressure"},
        {"source_id": "a" * 65},
        {"target_id": "a" * 129},
        {"condition": "a" * 65},
        {"observed_at": 2**63},
        {"expires_at": 2**63},
        {"observed_at": True},
        {"observed_at": "100"},
        {"expires_at": 99},
        {"version": True},
        {"source_version": 2},
        {"state": "restart"},
        {"summary": " \t "},
        {"summary": "command\nrestart"},
        {"summary": "x" * 401},
        {"metrics": {"private/path": 1}},
        {"metrics": {"n": True}},
        {"metrics": {"n": "80"}},
        {"metrics": {"n": float("nan")}},
        {"metrics": {"n": float("inf")}},
        {"metrics": {"v" + str(i): i for i in range(17)}},
        {"command": "restart"},
    ],
)
def test_observation_rejects_ambiguous_or_unbounded_input(change):
    with pytest.raises(ValidationError):
        Observation.model_validate(payload(**change))


def test_source_reads_reject_links_oversize_duplicates_and_nonfinite(tmp_path):
    path = tmp_path / "source.json"
    path.write_text('{"ok": 1}')
    assert read_json(path) == {"ok": 1}
    link = tmp_path / "link.json"
    link.symlink_to(path)
    with pytest.raises(ValueError):
        read_json(link)
    for content in (
        '{"a": 1, "a": 2}',
        '{"v": NaN}',
        json.dumps([1]),
        '{"v":' + "[" * 2000 + "0" + "]" * 2000 + "}",
    ):
        path.write_text(content)
        with pytest.raises(ValueError):
            read_json(path)
    path.write_bytes(b" " * (1024 * 1024 + 1))
    with pytest.raises(ValueError):
        read_json(path)
