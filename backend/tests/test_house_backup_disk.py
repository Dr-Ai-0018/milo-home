import hashlib
import json

import pytest

from milo_home.house_collectors import BackupSource, DiskSource
from milo_home.house_collectors_backup import BACKUP_CLASSES, collect_backup, evaluate_backup
from milo_home.house_collectors_disk import GIB, collect_disk, evaluate_disk

NOW = 1_800_000_000


def backup_source(tmp_path):
    return BackupSource(
        source_id="backup-health",
        target_id="awz-backup",
        config_file=tmp_path / "site.json",
        state_file=tmp_path / "state.json",
        health_unit="awz-backup-v2-health.service",
    )


def backup_data():
    content = json.dumps(
        {
            "version": 1,
            "repository": {"url": "private repository not to be published"},
            "classes": {
                name: {
                    "interval_seconds": 86400,
                    "stale_seconds": 172800,
                    "warn_when_due": True,
                }
                for name in BACKUP_CLASSES
            },
        }
    ).encode()
    state = {
        "version": 1,
        "classes": {
            name: {
                "status": "verified",
                "last_verified_at": NOW - 3600,
                "last_config_sha256": hashlib.sha256(content).hexdigest(),
            }
            for name in BACKUP_CLASSES
        },
    }
    properties = {
        "LoadState": "loaded",
        "ActiveState": "inactive",
        "Result": "success",
        "ExecMainStatus": "0",
        "ExecMainStartTimestamp": NOW - 100,
        "ExecMainExitTimestamp": NOW - 90,
    }
    return content, state, properties


def states(observations):
    return {item.condition: item.state for item in observations}


def test_backup_ignores_retired_class_and_does_not_read_status_as_heartbeat(tmp_path):
    source = backup_source(tmp_path)
    content, state, props = backup_data()
    state["classes"]["app-state"] = {"status": "failed"}
    source.config_file.write_bytes(content)
    source.state_file.write_text(json.dumps(state))
    before = {path: path.read_bytes() for path in tmp_path.iterdir()}
    seen = []

    def runner(unit):
        seen.append(unit)
        return props

    result = collect_backup(source, now=NOW, unit_runner=runner)
    assert seen == [source.health_unit]
    assert len(result) == 5 and set(states(result).values()) == {"normal"}
    assert {path: path.read_bytes() for path in tmp_path.iterdir()} == before
    assert "private repository" not in str(result)


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (
            {
                "status": "failed",
                "admission_deferred": "application_busy",
            },
            "attention",
        ),
        (
            {
                "status": "running",
                "execution_failure_pending": True,
            },
            "attention",
        ),
        ({"status": "verification_pending"}, "attention"),
        ({"last_verified_at": NOW - 86400}, "attention"),
        ({"last_verified_at": NOW - 172801}, "attention"),
        ({"last_config_sha256": "changed"}, "unknown"),
        ({"last_verified_at": NOW + 1}, "unknown"),
        ({"last_verified_at": True}, "unknown"),
    ],
)
def test_backup_freshness_failure_due_and_config_identity(tmp_path, change, expected):
    content, state, props = backup_data()
    state["classes"]["milo-paired"].update(change)
    result = evaluate_backup(backup_source(tmp_path), content, state, props, now=NOW)
    assert states(result)["backup-milo-paired"] == expected


def test_backup_dead_observer_and_missing_source_are_unknown(tmp_path):
    source = backup_source(tmp_path)
    content, state, props = backup_data()
    props["ExecMainExitTimestamp"] = NOW - 2101
    props["ExecMainStartTimestamp"] = NOW - 2110
    assert set(states(evaluate_backup(source, content, state, props, now=NOW)).values()) == {
        "unknown"
    }
    result = collect_backup(source, now=NOW, unit_runner=lambda _: props)
    assert len(result) == 5 and set(states(result).values()) == {"unknown"}


def disk_source(tmp_path):
    return DiskSource(
        source_id="disk-guard", target_id="root-fs", report_file=tmp_path / "disk.json"
    )


def disk_report(**changes):
    return {
        "recorded_at_unix": NOW - 20,
        "status": "ok",
        "level": "normal",
        "used_percent": 60,
        "available_bytes": 20 * GIB,
        "needs_attribution": False,
        "reasons": [],
        **changes,
    }


def test_disk_exit2_attribution_is_not_a_dead_service(tmp_path):
    source = disk_source(tmp_path)
    report = disk_report(
        status="error",
        level="pressure",
        used_percent=78.161,
        needs_attribution=True,
        reasons=["root_usage_pressure", "attribution_unknown"],
        attribution={
            "known": False,
            "private_log": "do not echo commands",
        },
        execution={
            "status": "plan_only",
            "authorized": True,
            "reason": "no_actions",
        },
    )
    source.report_file.write_text(json.dumps(report))
    before = source.report_file.read_bytes()
    result = collect_disk(source, now=NOW)
    assert states(result) == {
        "disk-pressure": "attention",
        "disk-attribution": "unknown",
        "disk-observer": "attention",
    }
    assert source.report_file.read_bytes() == before
    assert "do not echo" not in str(result)


@pytest.mark.parametrize(
    ("percent", "available", "expected"),
    [
        (69, 20, "normal"),
        (70, 20, "attention"),
        (80, 20, "attention"),
        (85, 20, "critical"),
        (60, 12, "attention"),
        (60, 8, "critical"),
    ],
)
def test_disk_pressure_boundaries(tmp_path, percent, available, expected):
    report = disk_report(used_percent=percent, available_bytes=available * GIB)
    assert (
        states(evaluate_disk(disk_source(tmp_path), report, now=NOW))["disk-pressure"] == expected
    )


def test_disk_stale_and_recovery_hysteresis(tmp_path):
    source = disk_source(tmp_path)
    stale = evaluate_disk(source, disk_report(recorded_at_unix=NOW - 1801), now=NOW)
    assert set(states(stale).values()) == {"unknown"}
    old = evaluate_disk(source, disk_report(available_bytes=8 * GIB), now=NOW)[0]
    held = evaluate_disk(source, disk_report(available_bytes=10 * GIB), now=NOW + 60, previous=old)[
        0
    ]
    assert held.state == "critical"
    held = evaluate_disk(
        source, disk_report(available_bytes=13 * GIB), now=NOW + 120, previous=held
    )[0]
    assert held.state == "attention"
    recovered = evaluate_disk(source, disk_report(), now=NOW + 180, previous=held)[0]
    assert recovered.state == "normal"
