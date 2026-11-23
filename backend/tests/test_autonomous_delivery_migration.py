"""Add delivery ownership without rewriting existing sources or authorizing old attempts."""

import sqlite3
from importlib.resources import files

import pytest
from test_autonomous_execution_migration import old_rows, v36

import milo_home.database as module


def original(tmp_path, monkeypatch):
    database = v36(tmp_path, monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(module, "MIGRATIONS", tuple(m for m in module.MIGRATIONS if m[0] <= 38))
        database.initialize()
    return database


def test_v38_nonempty_old_rows_remain_and_delivery_does_not_grant_execution(tmp_path, monkeypatch):
    database = original(tmp_path, monkeypatch)
    before = old_rows(database)
    database.initialize()
    with database.snapshot() as connection:
        for name, (columns, rows) in before.items():
            assert [
                {key: row[key] for key in columns}
                for row in connection.execute(f'SELECT * FROM "{name}"')
            ] == rows
        column = next(
            row
            for row in connection.execute("PRAGMA table_info(autonomous_execution)")
            if row[1] == "result_version"
        )
        assert column[4] == "1"  # Existing recorded requests keep their exact original schema.
        for table in ("autonomous_files", "autonomous_file_batches"):
            assert connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM autonomous_service").fetchone()[0] == 0


def test_failed_v39_rolls_back_all_new_tables_and_version_column(tmp_path, monkeypatch):
    database = original(tmp_path, monkeypatch)
    before = old_rows(database)
    text = files("milo_home").joinpath("migrations/039_autonomous_delivery.sql").read_text()

    class Broken:
        def joinpath(self, *parts):
            return self

        def read_text(self):
            return text + "\nSELECT * FROM synthetic_missing;"

    monkeypatch.setattr(module, "files", lambda _: Broken())
    with pytest.raises(sqlite3.OperationalError):
        database.initialize()
    assert old_rows(database) == before
    with database.snapshot() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 38
