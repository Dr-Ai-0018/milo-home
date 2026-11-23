"""Real SQLite policy/source lifecycle, cancellation and preserved history."""

import sqlite3
from importlib.resources import files
from uuid import uuid4

import pytest

import milo_home.database as module
from milo_home.autonomous_inputs import (
    AutonomousActivityInput,
    AutonomousFirstOpportunity,
    AutonomousPolicyInput,
)
from milo_home.autonomous_policy import AutonomousPolicy
from milo_home.autonomous_sources import AutonomousSources
from milo_home.database import CURRENT_SCHEMA_VERSION, RECORD_TABLES, Database
from milo_home.database_inspection import inspect_database
from milo_home.errors import ApiError
from milo_home.public_notes import PublicNotes
from milo_home.public_notes_models import PublicNoteInput
from milo_home.work_access import WorkAccess

NOW = 1_800_000_000


@pytest.fixture
def storage(tmp_path):
    tmp_path.chmod(0o700)
    database = Database(tmp_path / "home.sqlite3")
    database.initialize()
    workspace = str(uuid4())
    WorkAccess(database).register_workspace(workspace, "合成工作区", tmp_path)
    return (
        database,
        AutonomousPolicy(database, lambda: NOW),
        AutonomousSources(database, lambda: NOW),
        workspace,
    )


def enable(policy, workspace, *, expected_revision=0):
    first = AutonomousFirstOpportunity(id=uuid4(), due_at=NOW)
    result = policy.configure(
        AutonomousPolicyInput(purpose="明确授权的合成活动", enabled=True, workspace_id=workspace),
        expected_revision,
        first=first,
    )
    return result, str(first.id)


def intention(**changes):
    return AutonomousActivityInput(
        title="读一点书", summary="想整理一个想法", description="合成内容", **changes
    )


def test_defaults_and_explicit_first_source(storage):
    database, policy, _, workspace = storage
    assert policy.show() == {"policy": None, "workspace_id": None}
    disabled = policy.configure(AutonomousPolicyInput(purpose="自由选择"), 0)
    assert disabled["enabled"] is False
    assert disabled["publication"] == {"mode": "draft_only", "kinds": [], "sources": []}
    with pytest.raises(ApiError, match="activity_first_opportunity_required"):
        policy.configure(
            AutonomousPolicyInput(purpose="自由选择", enabled=True, workspace_id=workspace), 1
        )
    enabled, first = enable(policy, workspace, expected_revision=1)
    with database.connect() as connection:
        row = connection.execute(
            "SELECT * FROM autonomous_opportunities WHERE id=?", (first,)
        ).fetchone()
        assert row["source"] == "free_choice" and row["activity_id"] is None
        assert row["policy_revision"] == enabled["revision"]
        assert connection.execute("SELECT count(*) FROM autonomous_activities").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM autonomous_attempts").fetchone()[0] == 0


def test_revise_cancel_and_retry_do_not_resurrect_or_duplicate(storage):
    database, policy, sources, workspace = storage
    _, free = enable(policy, workspace)
    identity, opportunity = str(uuid4()), str(uuid4())
    sources.create(identity, intention())
    created = sources.schedule(opportunity, NOW + 100, 1, activity_id=identity, activity_revision=1)
    assert (
        sources.schedule(opportunity, NOW + 100, 1, activity_id=identity, activity_revision=1)
        == created
    )
    revised = sources.revise(identity, intention(state="set_aside"), 1)
    assert revised["revision"] == 2
    retry = sources.schedule(opportunity, NOW + 100, 1, activity_id=identity, activity_revision=1)
    assert retry["state"] == "cancelled"
    assert sources.create(identity, intention())["state"] == "set_aside"
    with pytest.raises(ApiError):
        sources.schedule(str(uuid4()), NOW + 100, 1, activity_id=identity, activity_revision=1)
    sources.cancel(free, 1)
    assert sources.schedule(free, NOW, 1)["state"] == "cancelled"
    with database.connect() as connection:
        assert (
            connection.execute("SELECT count(*) FROM autonomous_opportunities").fetchone()[0] == 2
        )
        assert (
            connection.execute("SELECT count(*) FROM autonomous_activity_revisions").fetchone()[0]
            == 2
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE autonomous_opportunities SET state='scheduled' WHERE id=?", (free,)
            )
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_policy_changes_cancel_only_scheduled_sources_and_keep_original_authorization(storage):
    database, policy, sources, workspace = storage
    _, first = enable(policy, workspace)
    with database.connect(write=True) as connection:
        connection.execute(
            "UPDATE autonomous_opportunities SET state='claimed' WHERE id=?", (first,)
        )
    policy.configure(AutonomousPolicyInput(purpose="修改授权范围"), 1)
    with database.connect() as connection:
        original = connection.execute(
            "SELECT * FROM autonomous_opportunities WHERE id=?", (first,)
        ).fetchone()
        assert original["state"] == "claimed" and original["policy_revision"] == 1
        assert (
            connection.execute("SELECT count(*) FROM autonomous_policy_revisions").fetchone()[0]
            == 2
        )
    with pytest.raises(ApiError):
        sources.schedule(str(uuid4()), NOW + 1, 2)
    with pytest.raises(ApiError):
        policy.configure(AutonomousPolicyInput(purpose="旧命令不能覆盖新政策"), 1)
    assert inspect_database(database.path)["autonomous_constraints_ok"]


def test_v35_migration_preserves_every_old_row_and_default_is_unconfigured(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    database = Database(tmp_path / "home.sqlite3")
    with monkeypatch.context() as patch:
        patch.setattr(module, "MIGRATIONS", tuple(m for m in module.MIGRATIONS if m[0] <= 35))
        database.initialize()
    PublicNotes(database).create(
        str(uuid4()),
        PublicNoteInput(
            title="合成旧内容",
            summary="摘要",
            body="保留原文",
            content_date="2026-11-22",
            category=None,
        ),
    )
    with database.connect() as connection:
        names = [
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        ]
        original = {
            name: [tuple(row) for row in connection.execute(f'SELECT * FROM "{name}"')]
            for name in names
        }
    database.initialize()
    with database.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == CURRENT_SCHEMA_VERSION
        for name, rows in original.items():
            assert [tuple(row) for row in connection.execute(f'SELECT * FROM "{name}"')] == rows
        assert all(
            connection.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] == 0
            for name in RECORD_TABLES
            if name.startswith("autonomous_")
        )
    assert inspect_database(database.path)["database_ok"]


def test_failed_migration_rolls_back_every_new_object(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    database = Database(tmp_path / "home.sqlite3")
    with monkeypatch.context() as patch:
        patch.setattr(module, "MIGRATIONS", tuple(m for m in module.MIGRATIONS if m[0] <= 35))
        database.initialize()
    migration = files("milo_home").joinpath("migrations", "036_autonomous_sources.sql").read_text()

    class Broken:
        def joinpath(self, *parts):
            return self

        def read_text(self):
            return migration + "\nSELECT * FROM synthetic_missing_table;\n"

    monkeypatch.setattr(module, "files", lambda _: Broken())
    with pytest.raises(sqlite3.OperationalError):
        database.initialize()
    with database.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 35
        assert (
            connection.execute(
                "SELECT name FROM sqlite_master WHERE name LIKE 'autonomous_%'"
            ).fetchall()
            == []
        )
