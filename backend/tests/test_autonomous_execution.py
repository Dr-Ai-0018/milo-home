"""Real native process/protocol tests using an isolated synthetic stdio peer."""

import json
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest
from test_autonomous_admission import activity_case as activity_case
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

from milo_home.autonomous_delivery import AutonomousDelivery
from milo_home.autonomous_recovery import recover_activity
from milo_home.autonomous_turn_result import result_schema
from milo_home.autonomous_worker import AutonomousWorker
from milo_home.cli import main
from milo_home.codex_config import CodexRuntime, NewawzConfig
from milo_home.codex_process import DirectUnit
from milo_home.codex_rpc import ProtocolError, StdioRpc
from milo_home.database import Database
from milo_home.errors import ApiError
from milo_home.execution_budget import ExecutionBudget
from milo_home.work_credentials import load_credential
from milo_home.work_runtime import WorkRuntime, configured_native_runtime


@pytest.fixture
def execution(activity_case, monkeypatch):
    case, runtime, policy, source, _ = activity_case
    peer = Path(__file__).parent / "fixtures/codex_activity.py"
    case[3][0] = "rest"
    monkeypatch.setattr(
        CodexRuntime,
        "command",
        lambda _, *, workspace: [sys.executable, str(peer), case[3][0], str(case[2])],
    )
    monkeypatch.setattr("milo_home.autonomous_process.DirectUnit", case[4][0])
    profile, key = case[0][0][-2:]
    config = NewawzConfig.load(profile)
    worker = AutonomousWorker(runtime, config, load_credential(config, key))
    return case, worker, policy, source


def requests(execution):
    return [json.loads(line) for line in execution[0][2].read_text().splitlines()]


def latest(worker):
    with worker.runtime.database.snapshot() as connection:
        identity = connection.execute("SELECT id FROM autonomous_attempts").fetchone()[0]
    return worker.store.get(identity)


def test_native_output_requires_nested_note_and_work_properties(execution):
    _, worker, _, source = execution
    assert worker.run(source, 60)["outcome"] == "completed"
    sent = next(request for request in requests(execution) if request["method"] == "turn/start")
    schema = sent["params"]["outputSchema"]
    for name in ("PublicNoteInput", "PublicWorkInput"):
        content = schema["$defs"][name]
        assert set(content["required"]) == set(content["properties"])
        assert "category" in content["required"]


def test_old_canonical_request_still_recovers_without_another_turn(execution, monkeypatch):
    _, worker, _, source = execution
    monkeypatch.setattr("milo_home.autonomous_delivery.request_result_schema", result_schema)
    report = worker.run(source, 60)
    assert report["outcome"] == "completed"
    row = latest(worker)
    before = requests(execution)
    sent = next(request for request in before if request["method"] == "turn/start")
    assert sent["params"]["outputSchema"] == result_schema(2)
    assert recover_activity(worker.runtime, row["id"])["outcome"] == "completed"
    assert requests(execution) == before


def test_one_real_source_one_native_turn_original_main_and_common_charge(execution):
    case, worker, _, source = execution
    report = worker.run(source, 60)
    assert report["outcome"] == "completed" and report["turns"] == 1
    recorded = requests(execution)
    assert [r["method"] for r in recorded] == [
        "initialize",
        "initialized",
        "thread/resume",
        "turn/start",
    ]
    resume = recorded[2]["params"]
    assert resume["threadId"] == "synthetic-main" and resume["model"] == "gpt-6.2-sol"
    assert resume["cwd"] == str(worker.runtime.journal.binding().cwd)
    assert resume["approvalPolicy"] == "on-request"
    assert resume["approvalsReviewer"] == "auto_review"
    context = json.loads(recorded[3]["params"]["input"][0]["text"].rsplit("\n", 1)[-1])
    assert context["kind"] == "autonomous_activity" and context["opportunity"]["id"] == source
    with worker.runtime.database.snapshot() as connection:
        result = connection.execute("SELECT * FROM autonomous_results").fetchone()
        assert json.loads(result["result"])["choice"] == "rest"
        assert (
            connection.execute("SELECT state FROM autonomous_opportunities").fetchone()[0]
            == "consumed"
        )
        for table in ("runs", "work_tasks", "messages"):
            assert connection.execute("SELECT count(*) FROM " + table).fetchone()[0] == 0
    assert (
        ExecutionBudget(worker.runtime.database, worker.runtime.clock).view()[
            "held_or_charged_launches"
        ]
        == 1
    )
    assert not worker.runtime.journal.outstanding()
    assert not list(worker.runtime.journal.path.parent.glob("*.env"))
    with pytest.raises(ApiError, match="activity_opportunity_taken"):
        worker.run(source, 60)
    assert len(requests(execution)) == len(recorded)
    assert len(case[4][1]) == 1


@pytest.mark.parametrize("scenario", ["invalid", "sensitive", "duplicate"])
def test_invalid_final_is_failed_once_without_sealed_result(execution, scenario):
    case, worker, _, source = execution
    case[3][0] = scenario
    assert worker.run(source, 60)["outcome"] == "failed"
    assert latest(worker)["failure_reason"] == "invalid_result"
    with worker.runtime.database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM autonomous_results").fetchone()[0] == 0
    with pytest.raises(ApiError):
        worker.run(source, 60)
    assert sum(r["method"] == "turn/start" for r in requests(execution)) == 1
    assert not worker.runtime.journal.outstanding()


def test_lost_acceptance_stays_occupied_even_after_confirmed_stop(execution, monkeypatch):
    case, worker, _, source = execution
    case[3][0] = "lost"

    def limited(*args, **kwargs):
        kwargs["deadline"] = time.monotonic() + 0.5
        return StdioRpc(*args, **kwargs)

    monkeypatch.setattr("milo_home.autonomous_process.StdioRpc", limited)
    with pytest.raises(ApiError, match="needs_reconciliation"):
        worker.run(source, 60)
    row = latest(worker)
    assert row["state"] == "needs_reconciliation" and row["accepted_turn_id"] is None
    monkeypatch.setattr("milo_home.autonomous_recovery.stop_family", lambda _: True)
    assert recover_activity(worker.runtime, row["id"])["outcome"] == "needs_reconciliation"
    with pytest.raises(ProtocolError, match="needs reconciliation"):
        worker.run(source, 60)
    assert len([r for r in requests(execution) if r["method"] == "turn/start"]) == 1
    assert worker.runtime.journal.outstanding()
    assert (
        ExecutionBudget(worker.runtime.database, worker.runtime.clock).view()["remaining_launches"]
        == 199
    )


def test_real_http_stop_is_requested_then_confirmed_on_same_idempotency_key(
    execution, client, monkeypatch
):
    case, worker, policy, source = execution
    owner = case[0][0][1]
    policy.set_access(owner, True)
    case[3][0] = "wait"
    key = str(uuid4())
    accepted = []
    record = AutonomousDelivery.record

    def stop_after_accept(self, event):
        record(self, event)
        if event["kind"] == "response" and event["id"] == self.request_id:
            row = worker.store.get(self.attempt["id"])
            body = {"expected_revision": row["revision"]}
            response = client.post(
                f"/api/activity-attempts/{row['id']}/stop",
                json=body,
                headers={"Idempotency-Key": key},
            )
            assert response.status_code == 202 and response.json()["state"] == "requested"
            accepted.append((body, response.json()))

    monkeypatch.setattr(AutonomousDelivery, "record", stop_after_accept)
    assert worker.run(source, 60)["outcome"] == "cancelled"
    row = latest(worker)
    response = client.post(
        f"/api/activity-attempts/{row['id']}/stop",
        json=accepted[0][0],
        headers={"Idempotency-Key": key},
    )
    assert response.status_code == 200 and response.json()["state"] == "confirmed"
    assert response.json()["operation_id"] == accepted[0][1]["operation_id"]
    assert [r["method"] for r in requests(execution)].count("turn/interrupt") == 1
    assert not worker.runtime.journal.outstanding()


def test_save_failure_recovery_keeps_original_completion_and_end_without_new_turn(
    execution, monkeypatch
):
    case, worker, _, source = execution
    database = worker.runtime.database
    with database.connect(write=True) as connection:
        connection.execute(
            "CREATE TRIGGER fail_seal BEFORE INSERT ON autonomous_results "
            "BEGIN SELECT RAISE(ABORT,'synthetic full disk'); END"
        )
    with pytest.raises(ApiError, match="needs_reconciliation"):
        worker.run(source, 60)
    row = latest(worker)
    original_end, original_terminal = row["stop_confirmed_at"], row["terminal_at"]
    recorded = requests(execution)
    assert row["validated_result_digest"] and row["state"] == "needs_reconciliation"
    case[0][1][0] += 120
    with database.connect(write=True) as connection:
        connection.execute("DROP TRIGGER fail_seal")
    monkeypatch.setattr("milo_home.autonomous_recovery.stop_family", lambda _: True)
    assert recover_activity(worker.runtime, row["id"])["outcome"] == "completed"
    assert latest(worker)["ended_at"] == original_end
    with database.snapshot() as connection:
        sealed = connection.execute("SELECT * FROM autonomous_results").fetchone()
        assert sealed["completed_at"] == original_terminal
        assert sealed["sealed_at"] == case[0][1][0]
    assert recover_activity(worker.runtime, row["id"])["outcome"] == "completed"
    assert requests(execution) == recorded


def test_unknown_stop_can_only_reconcile_original_completed_turn(execution, monkeypatch):
    case, worker, _, source = execution
    case[4][0].stop_confirmed = False
    with pytest.raises(ApiError, match="needs_reconciliation"):
        worker.run(source, 60)
    row = latest(worker)
    assert row["terminal"] == "completed" and row["stop_confirmed_at"] is None
    recorded = requests(execution)
    monkeypatch.setattr("milo_home.autonomous_recovery.stop_family", lambda _: True)
    assert recover_activity(worker.runtime, row["id"])["outcome"] == "completed"
    assert requests(execution) == recorded
    assert not worker.runtime.journal.outstanding()


def test_clock_rewind_at_settlement_keeps_occupancy_until_original_time(execution, monkeypatch):
    case, worker, _, source = execution
    settle = worker._settle

    def rewind(*args, **kwargs):
        case[0][1][0] -= 1
        return settle(*args, **kwargs)

    monkeypatch.setattr(worker, "_settle", rewind)
    with pytest.raises(ApiError, match="needs_reconciliation"):
        worker.run(source, 60)
    row = latest(worker)
    assert row["state"] == "needs_reconciliation"
    assert row["terminal_at"] > case[0][1][0]
    recorded = requests(execution)
    case[0][1][0] += 1
    monkeypatch.setattr("milo_home.autonomous_recovery.stop_family", lambda _: True)
    assert recover_activity(worker.runtime, row["id"])["outcome"] == "completed"
    assert requests(execution) == recorded


def test_copied_database_cannot_stop_original_native_family(execution, monkeypatch, tmp_path):
    case, worker, _, source = execution
    case[4][0].stop_confirmed = False
    with pytest.raises(ApiError, match="needs_reconciliation"):
        worker.run(source, 60)
    row = latest(worker)
    copied = Database(tmp_path / "copied.sqlite3")
    worker.runtime.database.backup(copied.path)
    copied_runtime = WorkRuntime(copied, worker.runtime.journal, worker.runtime.clock)
    monkeypatch.setattr(
        "milo_home.autonomous_recovery.stop_family",
        lambda _: pytest.fail("Copied SQL must not operate the original process family"),
    )
    assert recover_activity(copied_runtime, row["id"])["outcome"] == "needs_reconciliation"
    assert latest(worker)["state"] == "needs_reconciliation"


def test_real_systemd_activity_uses_original_family_and_confirms_cleanup(execution, monkeypatch):
    _, worker, _, source = execution
    monkeypatch.setattr("milo_home.autonomous_process.DirectUnit", DirectUnit)
    assert worker.run(source, 30)["outcome"] == "completed"
    row = latest(worker)
    snapshot = worker.runtime.journal.stream_snapshot(row["stream_id"])
    ready = [e for _, e in snapshot["entries"] if e.get("phase") == "ready"]
    assert ready[0]["unit"] == row["unit_name"]
    assert ready[0]["group"].endswith("/" + row["unit_name"])
    assert row["stop_confirmed_at"] is not None
    assert snapshot["stream"]["state"] == "closed"
    assert not worker.runtime.journal.outstanding()
    assert not list(worker.runtime.journal.path.parent.glob("*.env"))


def test_actual_cli_run_then_recovery_never_changes_thread_model_or_sends_again(
    execution, monkeypatch, capsys
):
    case, worker, _, source = execution
    monkeypatch.setenv("MILO_DATABASE", str(worker.runtime.database.path))
    original = configured_native_runtime

    def with_clock(database, directory, config):
        return original(database, directory, config, clock=worker.runtime.clock)

    monkeypatch.setattr("milo_home.autonomous_execution_cli.configured_native_runtime", with_clock)
    common = ["milo-home", "activity"]
    home = str(worker.runtime.journal.path.parent)
    profile, key = case[0][0][-2:]
    monkeypatch.setattr(
        sys,
        "argv",
        common
        + [
            "run",
            "--opportunity",
            source,
            "--native-home",
            home,
            "--profile",
            str(profile),
            "--credential-file",
            str(key),
            "--timeout",
            "60",
            "--execute",
        ],
    )
    main()
    report = json.loads(capsys.readouterr().out)
    assert report["outcome"] == "completed" and report["turns"] == 1
    before = requests(execution)
    monkeypatch.setattr(
        sys,
        "argv",
        common
        + [
            "recover",
            "--attempt",
            report["attempt_id"],
            "--native-home",
            home,
            "--confirm-stop",
        ],
    )
    main()
    assert json.loads(capsys.readouterr().out) == report
    assert requests(execution) == before
