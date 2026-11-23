"""Exercise the actual local command entry without execution runtime or model access."""

import json
import sqlite3
import sys
import time
from uuid import uuid4

import pytest

from milo_home.cli import main
from milo_home.database import CURRENT_SCHEMA_VERSION, Database
from milo_home.work_access import WorkAccess


@pytest.fixture
def activity_cli(tmp_path, monkeypatch, capsys):
    tmp_path.chmod(0o700)
    database = Database(tmp_path / "home.sqlite3")
    database.initialize()
    monkeypatch.setenv("MILO_DATABASE", str(database.path))

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["milo-home", "activity", *map(str, args)])
        main()
        return json.loads(capsys.readouterr().out)

    return database, run


def write_input(tmp_path, **values):
    path = tmp_path / "synthetic-input.json"
    path.write_text(json.dumps(values, ensure_ascii=False), encoding="utf-8")
    return path


def test_cli_grant_and_revoke_are_seen_by_the_real_authenticated_api(client, monkeypatch, capsys):
    from conftest import activate

    user = activate(client)[0].json()
    monkeypatch.setenv("MILO_DATABASE", str(client.app.state.database.path))
    for action, expected in (("grant", "granted"), ("revoke", "denied")):
        monkeypatch.setattr(
            sys, "argv", ["milo-home", "activity", "access", action, "--user", user["id"]]
        )
        main()
        assert json.loads(capsys.readouterr().out)["state"] == expected
        assert client.get("/api/auth/me").json()["activity_access"]["state"] == expected
        assert client.get("/api/activities").status_code == (200 if action == "grant" else 403)
        assert client.get("/api/workspaces").json() == []


def test_real_cli_policy_intention_schedule_revision_and_cancel(activity_cli, tmp_path):
    database, run = activity_cli
    assert run("policy", "show")["policy"] is None
    source = write_input(tmp_path, purpose="只做合成验证")
    disabled = run("policy", "configure", "--file", source, "--expected-revision", "0")
    assert not disabled["enabled"]
    workspace, first, identity, opportunity = (str(uuid4()) for _ in range(4))
    WorkAccess(database).register_workspace(workspace, "合成工作区", tmp_path)
    source = write_input(tmp_path, purpose="自由安排", enabled=True, workspace_id=workspace)
    due = int(time.time()) + 100
    policy = run(
        "policy",
        "configure",
        "--file",
        source,
        "--expected-revision",
        "1",
        "--first-opportunity",
        first,
        "--due-at",
        due,
    )
    assert policy["enabled"] and policy["publication"]["mode"] == "draft_only"
    source = write_input(tmp_path, title="散步想法", summary="合成摘要", description="合成安排")
    created = run("create", "--id", identity, "--file", source)
    assert run("create", "--id", identity, "--file", source) == created
    scheduled = run(
        "opportunity",
        "schedule",
        "--id",
        opportunity,
        "--due-at",
        due + 10,
        "--policy-revision",
        "2",
        "--activity-id",
        identity,
        "--activity-revision",
        "1",
    )
    assert scheduled["source"] == "activity"
    source = write_input(
        tmp_path, title="散步想法", summary="合成摘要", description="先放一放", state="set_aside"
    )
    revised = run("revise", "--id", identity, "--file", source, "--expected-revision", "1")
    assert revised["state"] == "set_aside" and revised["revision"] == 2
    assert run("show", "--id", identity)["description"] == "先放一放"
    assert run("opportunity", "show", "--id", opportunity)["state"] == "cancelled"
    assert (
        run("opportunity", "cancel", "--id", first, "--expected-revision", "1")["state"]
        == "cancelled"
    )
    with database.connect() as connection:
        assert connection.execute("SELECT count(*) FROM autonomous_attempts").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM runs").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM work_tasks").fetchone()[0] == 0


def test_public_capability_requires_explicit_confirmation_and_invalid_input_is_sanitized(
    activity_cli, tmp_path, capsys
):
    _, run = activity_cli
    publication = {"mode": "publish_authorized", "kinds": ["note"], "sources": ["activity_output"]}
    source = write_input(tmp_path, purpose="公开能力独立授权", publication=publication)
    with pytest.raises(SystemExit) as denied:
        run("policy", "configure", "--file", source, "--expected-revision", "0")
    assert denied.value.code == 1
    capsys.readouterr()
    assert run("policy", "show")["policy"] is None
    granted = run(
        "policy", "configure", "--file", source, "--expected-revision", "0", "--confirm-public"
    )
    assert not granted["enabled"] and granted["publication"] == publication
    source = write_input(tmp_path, purpose="范围", unexpected="synthetic-private-value")
    with pytest.raises(SystemExit):
        run("policy", "configure", "--file", source, "--expected-revision", "1")
    output = capsys.readouterr()
    assert "synthetic-private-value" not in output.out + output.err


@pytest.mark.parametrize("exists", [False, True])
def test_cli_never_creates_or_migrates_a_database(tmp_path, monkeypatch, exists):
    path = tmp_path / "not-current.sqlite3"
    if exists:
        with sqlite3.connect(path) as connection:
            connection.execute(f"PRAGMA user_version={CURRENT_SCHEMA_VERSION - 1}")
    monkeypatch.setenv("MILO_DATABASE", str(path))
    monkeypatch.setattr(sys, "argv", ["milo-home", "activity", "policy", "show"])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 1 and path.exists() is exists
    if exists:
        with sqlite3.connect(path) as connection:
            assert (
                connection.execute("PRAGMA user_version").fetchone()[0]
                == CURRENT_SCHEMA_VERSION - 1
            )
            assert connection.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0
