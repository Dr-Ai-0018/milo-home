"""Additive v42 migration, rollback, and independent backup with recovery records."""

import sqlite3
from importlib.resources import files

import pytest
from test_autonomous_execution_migration import old_rows, v36

import milo_home.database as module
from milo_home.database import Database
from milo_home.execution_recovery_integrity import recovery_constraints_ok


def v41(tmp_path, monkeypatch):
    database = v36(tmp_path, monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(module, "MIGRATIONS", tuple(m for m in module.MIGRATIONS if m[0] <= 41))
        database.initialize()
    return database


def test_v42_preserves_all_old_rows_and_identity_and_backup(tmp_path, monkeypatch):
    database = v41(tmp_path, monkeypatch)
    before = old_rows(database)
    identity = database.path.stat().st_dev, database.path.stat().st_ino
    database.initialize()
    after = old_rows(database)
    assert all(after[name] == value for name, value in before.items())
    assert identity == (database.path.stat().st_dev, database.path.stat().st_ino)
    with database.snapshot() as connection:
        assert recovery_constraints_ok(connection)
        assert connection.execute("SELECT count(*) FROM native_network_policies").fetchone()[0] == 0
    backup = tmp_path / "recovery-backup.sqlite3"
    database.backup(backup)
    assert old_rows(Database(backup)) == after


def test_failed_v42_rolls_back_all_added_tables_and_triggers(tmp_path, monkeypatch):
    database = v41(tmp_path, monkeypatch)
    before = old_rows(database)
    migration = files("milo_home").joinpath("migrations/042_execution_recovery.sql").read_text()

    class Broken:
        def joinpath(self, *parts):
            return self

        def read_text(self):
            return migration + "\nSELECT * FROM synthetic_missing;"

    monkeypatch.setattr(module, "files", lambda _: Broken())
    with pytest.raises(sqlite3.OperationalError):
        database.initialize()
    assert old_rows(database) == before
    with database.snapshot() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 41
