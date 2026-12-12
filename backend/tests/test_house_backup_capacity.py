import json
import sqlite3

import pytest

from milo_home.house_backup_capacity import BackupCapacity, collect_capacity
from milo_home.house_collectors import Source
from milo_home.maintenance_capacity import online_count

SOURCE = Source(source_id="backup", target_id="backup")
REPORT = BackupCapacity(
    observed_at=10000,
    families=80,
    hot_bytes=10,
    cold_bytes=10,
    segments=1,
    families_limit=256,
    hot_bytes_limit=24 * 1024**2,
    cold_bytes_limit=256 * 1024**2,
    segments_limit=10000,
)


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"families": 191}, "normal"),
        ({"families": 192}, "attention"),
        ({"families": 230}, "attention"),
        ({"families": 231}, "critical"),
        ({"families": 257, "segments": 8000}, "critical"),
        ({"hot_bytes": 18 * 1024**2}, "attention"),
        ({"segments": 9000}, "critical"),
        ({"cold_bytes": 192 * 1024**2}, "attention"),
        ({"observed_at": 6400}, "unknown"),
        ({"observed_at": 10001}, "unknown"),
        ({"families": True}, "unknown"),
        ({"cold_bytes_limit": 0}, "unknown"),
    ],
)
def test_capacity_boundaries(tmp_path, changes, expected):
    path = tmp_path / "report"
    path.write_text(json.dumps({**REPORT.model_dump(), **changes}))
    path.chmod(0o600)
    result = collect_capacity(SOURCE, path, now=10000)
    assert result.condition == "backup-capacity"
    assert result.state == expected


def test_expiry_is_not_renewed(tmp_path):
    path = tmp_path / "report"
    assert collect_capacity(SOURCE, path, now=10000).state == "unknown"
    path.write_text(REPORT.model_dump_json())
    path.chmod(0o600)
    assert collect_capacity(SOURCE, path, now=13590).expires_at == 13600


def test_online_count_includes_overlays():
    with sqlite3.connect(":memory:") as db:
        db.executescript("""
            CREATE TABLE streams(id TEXT PRIMARY KEY);
            INSERT INTO streams VALUES ('hot'), ('base'), ('overlay');
            PRAGMA user_version=2;
        """)
        assert online_count(db) == 3
        db.executescript("""
            PRAGMA user_version=3;
            CREATE TABLE stream_archives(stream TEXT PRIMARY KEY);
            INSERT INTO stream_archives VALUES ('base'), ('overlay');
            CREATE TABLE entries(stream TEXT);
            INSERT INTO entries VALUES ('overlay'), ('overlay');
        """)
        assert online_count(db) == 2
