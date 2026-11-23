"""v40 appends content identities without changing a nonempty v39 source database."""

import sqlite3
from importlib.resources import files

import pytest
from test_autonomous_delivery_migration import original
from test_autonomous_execution_migration import old_rows

import milo_home.database as module


def v39(tmp_path, monkeypatch):
    database = original(tmp_path, monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(module, "MIGRATIONS", tuple(m for m in module.MIGRATIONS if m[0] <= 39))
        database.initialize()
    return database


def test_v39_rows_preserved_and_no_content_or_public_capability_is_created(tmp_path, monkeypatch):
    database = v39(tmp_path, monkeypatch)
    before = old_rows(database)
    database.initialize()
    with database.snapshot() as connection:
        for name, (columns, rows) in before.items():
            assert [
                {key: row[key] for key in columns}
                for row in connection.execute(f'SELECT * FROM "{name}"')
            ] == rows
        assert (
            connection.execute("SELECT count(*) FROM autonomous_content_actions").fetchone()[0] == 0
        )
        assert (
            connection.execute("SELECT count(*) FROM autonomous_content_owners").fetchone()[0] == 0
        )


def test_failed_v40_rolls_back_owners_actions_and_triggers(tmp_path, monkeypatch):
    database = v39(tmp_path, monkeypatch)
    before = old_rows(database)
    text = files("milo_home").joinpath("migrations/040_autonomous_content_actions.sql").read_text()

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
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 39
