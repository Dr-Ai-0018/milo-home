"""v38 is additive and atomic over an existing nonempty v37 database."""

import sqlite3
from importlib.resources import files

import pytest
from test_autonomous_execution_migration import old_rows, v36

import milo_home.database as module
from milo_home.database import CURRENT_SCHEMA_VERSION


def original(tmp_path, monkeypatch):
    database = v36(tmp_path, monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(module, "MIGRATIONS", tuple(m for m in module.MIGRATIONS if m[0] <= 37))
        database.initialize()
    return database


def test_v37_rows_and_columns_survive_with_no_automatic_service_enabled(tmp_path, monkeypatch):
    database = original(tmp_path, monkeypatch)
    before = old_rows(database)
    database.initialize()
    with database.snapshot() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == CURRENT_SCHEMA_VERSION
        for name, (columns, rows) in before.items():
            assert [
                {key: row[key] for key in columns}
                for row in connection.execute(f'SELECT * FROM "{name}"')
            ] == rows
        assert connection.execute("SELECT count(*) FROM autonomous_service").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM autonomous_applications").fetchone()[0] == 0


def test_failed_v38_rolls_back_tables_column_and_triggers(tmp_path, monkeypatch):
    database = original(tmp_path, monkeypatch)
    before = old_rows(database)
    migration = files("milo_home").joinpath("migrations/038_autonomous_scheduling.sql").read_text()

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
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 37
