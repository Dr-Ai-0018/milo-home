"""Paired third-source evidence and historical archival using a real synthetic native peer."""

import json
import sqlite3
from copy import deepcopy
from uuid import uuid4

import pytest
from test_autonomous_admission import activity_case as activity_case
from test_autonomous_execution import execution as execution
from test_autonomous_execution import latest, requests
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units
from test_workspace_backup import commit

from milo_home.autonomous_turn_result import result_schema
from milo_home.codex_journal import PrivateJournal
from milo_home.codex_rpc import StdioRpc
from milo_home.database import Database
from milo_home.database_inspection import inspect_database
from milo_home.errors import ApiError
from milo_home.journal_retention import archive, inspect
from milo_home.paired_autonomous import _partial_protocol
from milo_home.paired_backup import capture_generation, rehearse_generation
from milo_home.workspace_git import git

pytestmark = pytest.mark.parametrize("native_reply_case", [str(uuid4())], indirect=True)


@pytest.fixture
def backup_case(execution):
    case, worker, _, _ = execution
    directory = case[0][0][4]
    root = directory / "paired"
    root.mkdir(mode=0o700)
    home = worker.runtime.journal.path.parent
    workspace = worker.runtime.journal.binding().cwd
    thread = worker.runtime.journal.binding().thread_id
    (home / "sessions").mkdir(mode=0o700)
    (home / "sessions/rollout.jsonl").write_text(
        json.dumps({"type": "session_meta", "payload": {"id": thread}}) + "\n"
    )
    with sqlite3.connect(home / "state_5.sqlite") as db:
        db.execute("CREATE TABLE threads(id TEXT PRIMARY KEY)")
        db.execute("INSERT INTO threads VALUES (?)", (thread,))
    git(workspace, "init", "--template=", "--initial-branch=main")
    (workspace / "README").write_text("Synthetic activity workspace\n")
    git(workspace, "add", "README")
    commit(workspace, "Synthetic activity source")
    return execution, root, home, workspace


def capture(case, *, output="archive", **kwargs):
    execution, root, home, workspace = case
    worker = execution[1]
    return capture_generation(
        worker.runtime.database, home, workspace, root / output, writers_stopped=True, **kwargs
    )


@pytest.mark.parametrize("request_format", ["canonical", "strict"])
def test_rest_is_an_activity_not_a_reply_and_restores_offline_after_original_home_moves(
    backup_case,
    monkeypatch,
    request_format,
):
    if request_format == "canonical":
        monkeypatch.setattr("milo_home.autonomous_delivery.request_result_schema", result_schema)
    execution, root, home, _ = backup_case
    _, worker, _, source = execution
    report = worker.run(source, 60)
    before = latest(worker)
    recorded = requests(execution)
    captured = capture(backup_case)
    manifest = json.loads((root / "archive/manifest.json").read_bytes())
    assert manifest["version"] == 5
    assert (
        manifest["baseline"]["business"]["autonomous"]["executions"][0]["id"]
        == report["attempt_id"]
    )
    home.rename(root / "original-home-away")
    restored = rehearse_generation(root / "archive", root / "restored", captured["manifest_sha256"])
    assert restored["file_restore_verified"] and not restored["automatic_resume"]
    database = Database(root / "restored/business.sqlite3")
    with database.snapshot() as connection:
        after = connection.execute("SELECT * FROM autonomous_attempts").fetchone()
        assert after["state"] == "completed" and after["ended_at"] == before["ended_at"]
        result = json.loads(
            connection.execute("SELECT result FROM autonomous_results").fetchone()[0]
        )
        assert result["choice"] == "rest" and result["next_check_at"] is None
    assert requests(execution) == recorded
    assert not restored["execution_binding_verified"] and not restored["protocol_restore_verified"]


def test_activity_backup_rejects_schema_mutation_before_acceptance(backup_case):
    execution, _, _, _ = backup_case
    _, worker, _, source = execution
    assert worker.run(source, 60)["outcome"] == "completed"
    attempt = latest(worker)
    snapshot = deepcopy(worker.runtime.journal.stream_snapshot(attempt["stream_id"]))
    for _, event in snapshot["entries"]:
        if event.get("kind") == "intent" and event["request"]["method"] == "turn/start":
            event["request"]["params"]["outputSchema"]["title"] = "Unrecognized format"
    with pytest.raises(ValueError, match="original frozen input"):
        _partial_protocol(worker.runtime.journal, attempt, snapshot)


def test_successful_activity_can_enter_existing_cold_storage_without_running_again(backup_case):
    execution, _, _, _ = backup_case
    _, worker, _, source = execution
    worker.run(source, 60)
    stream = latest(worker)["stream_id"]
    before = len(requests(execution))
    admission = inspect(worker.runtime, stream_id=stream)["admission"]
    assert admission["eligible"] and admission["scope"]["kind"] == "activity"
    assert archive(worker.runtime, stream)["archived"]
    assert inspect(worker.runtime, stream_id=stream)["admission"] == admission
    assert len(requests(execution)) == before
    captured = capture(backup_case)
    result = rehearse_generation(
        backup_case[1] / "archive", backup_case[1] / "restored", captured["manifest_sha256"]
    )
    assert result["file_restore_verified"]


def test_unknown_activity_remains_unknown_and_occupied_after_file_restore(backup_case, monkeypatch):
    import time

    execution, root, _, _ = backup_case
    case, worker, _, source = execution
    case[3][0] = "lost"

    def limited(*args, **kwargs):
        kwargs["deadline"] = time.monotonic() + 0.5
        return StdioRpc(*args, **kwargs)

    monkeypatch.setattr("milo_home.autonomous_process.StdioRpc", limited)
    with pytest.raises(ApiError, match="needs_reconciliation"):
        worker.run(source, 60)
    row = latest(worker)
    before = len(requests(execution))
    assert not inspect(worker.runtime, stream_id=row["stream_id"])["admission"]["eligible"]
    captured = capture(backup_case)
    result = rehearse_generation(root / "archive", root / "restored", captured["manifest_sha256"])
    assert result["business"]["active_activity_attempts_retained"] == 1
    db = Database(root / "restored/business.sqlite3")
    status = inspect_database(db.path)
    assert status["active_activity_attempts"][0]["state"] == "needs_reconciliation"
    journal = PrivateJournal(root / "restored/runtime", initialize=False, read_only=True)
    assert journal.outstanding()
    assert not result["automatic_resume"] and len(requests(execution)) == before
