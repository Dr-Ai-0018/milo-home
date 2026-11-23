"""Append execution facts without rewriting v36 activity history or old source identity."""

import sqlite3
from importlib.resources import files
from uuid import uuid4

import pytest

import milo_home.database as module
from milo_home.autonomous_inputs import AutonomousFirstOpportunity, AutonomousPolicyInput
from milo_home.autonomous_policy import AutonomousPolicy
from milo_home.database import CURRENT_SCHEMA_VERSION, Database
from milo_home.work_access import WorkAccess


def v36(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    database = Database(tmp_path / "home.sqlite3")
    with monkeypatch.context() as patch:
        patch.setattr(module, "MIGRATIONS", tuple(m for m in module.MIGRATIONS if m[0] <= 36))
        database.initialize()
    workspace, source = str(uuid4()), str(uuid4())
    WorkAccess(database).register_workspace(workspace, "合成工作区", tmp_path)
    AutonomousPolicy(database, lambda: 100).configure(
        AutonomousPolicyInput(purpose="原v36安排", enabled=True, workspace_id=workspace),
        0,
        first=AutonomousFirstOpportunity(id=source, due_at=100),
    )
    with database.connect(write=True) as connection:
        connection.execute(
            "UPDATE autonomous_opportunities SET state='claimed' WHERE id=?", (source,)
        )
        connection.execute(
            "INSERT INTO autonomous_attempts "
            "(id,revision,opportunity_id,opportunity_revision,state,created_at) "
            "VALUES (?,1,?,1,'reserved',100)",
            (str(uuid4()), source),
        )
    return database


def old_rows(database):
    with database.snapshot() as connection:
        names = [
            r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        ]
        return {
            name: (
                [r[1] for r in connection.execute(f'PRAGMA table_info("{name}")')],
                [dict(r) for r in connection.execute(f'SELECT * FROM "{name}"')],
            )
            for name in names
        }


def test_v36_every_old_column_and_row_survives_with_no_new_execution_permission(
    tmp_path, monkeypatch
):
    database = v36(tmp_path, monkeypatch)
    before = old_rows(database)
    database.initialize()
    with database.snapshot() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == CURRENT_SCHEMA_VERSION
        for name, (columns, rows) in before.items():
            actual = [
                {key: row[key] for key in columns}
                for row in connection.execute(f'SELECT * FROM "{name}"')
            ]
            assert actual == rows
        assert connection.execute("SELECT count(*) FROM autonomous_execution").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM autonomous_results").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM autonomous_stops").fetchone()[0] == 0


def test_failed_v37_rolls_back_added_columns_tables_and_triggers(tmp_path, monkeypatch):
    database = v36(tmp_path, monkeypatch)
    before = old_rows(database)
    migration = (
        files("milo_home").joinpath("migrations", "037_autonomous_execution.sql").read_text()
    )

    class Broken:
        def joinpath(self, *parts):
            return self

        def read_text(self):
            return migration + "\nSELECT * FROM synthetic_missing_table;\n"

    monkeypatch.setattr(module, "files", lambda _: Broken())
    with pytest.raises(sqlite3.OperationalError):
        database.initialize()
    assert old_rows(database) == before
    with database.snapshot() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 36
