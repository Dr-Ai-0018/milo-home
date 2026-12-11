"""The monitor consumes published backup facts without renewing old data or executing jobs."""

import json
import sys

import pytest
from test_house_backup_disk import NOW, backup_data, states

from milo_home.house_backup_observation import CHECK_AGES, CONDITIONS, evaluate_observation
from milo_home.house_collectors import BackupSource
from milo_home.house_collectors_backup import BACKUP_CLASSES, collect_backup
from milo_home.house_monitor_config import CollectorConfiguration


@pytest.fixture
def published_backup(tmp_path):
    source = BackupSource(
        source_id="backup-health",
        target_id="awz-backup",
        config_file=tmp_path / "site.json",
        observation_file=tmp_path / "observation.json",
    )
    content, _, _ = backup_data()
    document = {
        "schema": 1,
        "observed_at": NOW - 60,
        "healthy": True,
        "classes": {
            name: {
                "status": "verified",
                "fresh": True,
                "health": "healthy",
                "last_captured_at": NOW - 3600,
                "last_verified_at": NOW - 3500,
                "snapshot_id": "private-snapshot-not-to-be-published",
            }
            for name in BACKUP_CLASSES
        },
        "checks": {
            name: {
                "last_verified_at": NOW - 3600,
                "fresh": True,
            }
            for name in CHECK_AGES
        },
        "retired_pending": {},
        "private_unknown_field": "private-repository-and-credentials-not-to-be-published",
    }
    source.config_file.write_bytes(content)
    source.observation_file.write_text(json.dumps(document))
    return source, content, document


def evaluate(case, now=NOW):
    source, content, document = case
    return evaluate_observation(source, content, document, now=now)


def test_authoritative_input_is_read_only_and_does_not_execute_backup_or_systemctl(
    published_backup,
):
    source, _, _ = published_backup
    before = {path: path.read_bytes() for path in source.config_file.parent.iterdir()}
    result = collect_backup(
        source, now=NOW, unit_runner=lambda _: pytest.fail("No systemd or backup execution")
    )
    assert tuple(states(result)) == CONDITIONS
    assert set(states(result).values()) == {"normal"}
    assert {path: path.read_bytes() for path in source.config_file.parent.iterdir()} == before
    assert "private-" not in str(result)
    assert not any(name == "awz_backup" or name.startswith("awz_backup.") for name in sys.modules)


def test_config_format_and_private_scope_hash_do_not_override_authority(published_backup):
    source, content, document = published_backup
    document["classes"]["db-core"]["scope_sha256"] = "opaque-authoritative-semantic-identity"
    pretty = json.dumps(json.loads(content), indent=4).encode()
    assert pretty != content
    assert evaluate_observation(source, pretty, document, now=NOW) == evaluate(published_backup)
    document["classes"]["db-core"].update(fresh=False, health="unhealthy")
    assert states(evaluate(published_backup))["backup-db-core"] == "attention"


def test_old_capture_cannot_be_renewed_by_recent_verification_or_fresh_flag(published_backup):
    entry = published_backup[2]["classes"]["db-core"]
    entry.update(last_captured_at=NOW - 172801, last_verified_at=NOW - 120)
    result = evaluate(published_backup)
    assert states(result)["backup-db-core"] == "attention"
    assert states(result)["backup-observer"] == "attention"
    fact = next(item for item in result if item.condition == "backup-db-core")
    assert fact.metrics["captured_age_seconds"] == 172801
    assert fact.metrics["verified_age_seconds"] == 120


def test_data_and_checks_age_as_time_passes_even_if_published_flags_stay_fresh(published_backup):
    source, _, document = published_backup
    document["classes"]["app-files"]["last_captured_at"] = NOW - 172790
    document["checks"]["repository_data"]["last_verified_at"] = NOW - 172790
    result = evaluate(published_backup, now=NOW + 20)
    assert states(result)["backup-app-files"] == "attention"
    assert states(result)["backup-repository-data"] == "attention"
    assert source.max_age_seconds > 80


@pytest.mark.parametrize("check", CHECK_AGES)
@pytest.mark.parametrize("change", [{"fresh": False}, {"last_status": "failed"}])
def test_check_failure_and_backlog_cannot_hide_behind_healthy_class_flags(
    published_backup, check, change
):
    published_backup[2]["checks"][check].update(change)
    actual = states(evaluate(published_backup))
    assert actual["backup-" + check.replace("_", "-")] == "attention"
    assert actual["backup-observer"] == "attention"
    assert all(actual["backup-" + name] == "normal" for name in BACKUP_CLASSES)


def test_pending_repository_retry_and_retired_unknown_execution_are_visible(published_backup):
    document = published_backup[2]
    document["checks"]["repository"]["next_attempt_at"] = NOW + 900
    document["retired_pending"] = {"private-retired-source": "needs_reconciliation"}
    result = evaluate(published_backup)
    assert states(result)["backup-repository"] == "attention"
    assert states(result)["backup-retired-pending"] == "attention"
    assert states(result)["backup-observer"] == "attention"
    assert "private-retired-source" not in str(result)


@pytest.mark.parametrize("observed", [NOW - 2101, NOW + 1, True])
def test_dead_or_invalid_heartbeat_marks_every_observation_unknown(published_backup, observed):
    source, _, document = published_backup
    document["observed_at"] = observed
    source.observation_file.write_text(json.dumps(document))
    result = collect_backup(source, now=NOW)
    assert len(result) == 10
    assert set(states(result).values()) == {"unknown"}


@pytest.mark.parametrize(
    "corrupt",
    [
        lambda d: d.update(schema=True),
        lambda d: d.update(healthy="true"),
        lambda d: d["checks"].pop("milo_restore"),
        lambda d: d["classes"].pop("host-files"),
        lambda d: d["classes"]["db-core"].update(last_captured_at=NOW + 1),
        lambda d: d["classes"]["db-core"].update(last_verified_at=NOW - 1),
        lambda d: d["classes"]["db-core"].update(last_captured_at=True),
        lambda d: d["classes"]["db-core"].update(last_captured_at=None),
        lambda d: d["checks"]["repository"].update(fresh="true"),
        lambda d: d["checks"]["repository_data"].update(last_verified_at=NOW + 1),
    ],
)
def test_malformed_authority_is_unknown_without_legacy_fallback(published_backup, corrupt):
    source, _, document = published_backup
    corrupt(document)
    source.observation_file.write_text(json.dumps(document))
    assert set(states(collect_backup(source, now=NOW)).values()) == {"unknown"}


def test_missing_authority_does_not_reuse_legacy_success(published_backup):
    source = published_backup[0]
    source.observation_file.unlink()
    assert set(states(collect_backup(source, now=NOW)).values()) == {"unknown"}


def test_configuration_accepts_authority_without_legacy_paths_and_rejects_unbound_source(tmp_path):
    config = CollectorConfiguration(
        state_directory=tmp_path / "state",
        spool_directory=tmp_path / "spool",
        spool_uid=0,
        backup={
            "source_id": "backup",
            "target_id": "host",
            "config_file": tmp_path / "site.json",
            "observation_file": tmp_path / "observation.json",
        },
    )
    assert config.backup.state_file is None and config.backup.health_unit is None
    with pytest.raises(ValueError, match="requires an observation"):
        BackupSource(source_id="backup", target_id="host", config_file=tmp_path / "site.json")
