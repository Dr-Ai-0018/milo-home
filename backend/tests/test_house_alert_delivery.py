"""Synthetic native routing, original execution policy and recovery; no paid calls."""

import json
import sqlite3
from uuid import uuid4

import pytest
from test_house_alert_intake import SECRET, observation
from test_house_alert_queue import queued_alert as queued_alert
from test_journal_retention_scope import reply_report
from test_native_reply_execution import native_reply_case as native_reply_case
from test_native_reply_execution import requests, tick
from test_reply_execution import latest, ready, send
from test_reply_readiness import preparation as preparation
from test_shared_billing_execution import shared_reply as shared_reply
from test_work_process import fake_units as fake_units
from test_workspace_backup import commit

from milo_home.codex_journal import PrivateJournal
from milo_home.database import Database
from milo_home.dispatch import DispatchStore
from milo_home.journal_retention import archive
from milo_home.native_messages import NativeMessageStore
from milo_home.native_network_policy import configure
from milo_home.native_reply_delivery import NativeReplyDelivery
from milo_home.paired_backup import capture_generation, rehearse_generation
from milo_home.reply_recovery import replay
from milo_home.work_runtime import WorkRuntime
from milo_home.workspace_git import git


def start(queued_alert):
    native = queued_alert[0]
    native[3][0] = "auto-house"
    ready(native[0])
    return native


@pytest.mark.parametrize("native_reply_case", [str(uuid4())], indirect=True)
def test_synthetic_receipt_roundtrip_retains_events_and_native_associations(
    queued_alert, monkeypatch
):
    from milo_home.house_operations import HouseOperations
    from milo_home.house_operations_models import OperationRecord

    native = start(queued_alert)
    _, store, policy, now, _, receipt = queued_alert
    case, journal, _, _, _ = native
    directory = case[0][4]
    original = NativeReplyDelivery.execute

    def recorded(delivery):
        result = original(delivery)
        record = OperationRecord(
            action_id=uuid4(),
            event_id=receipt["event_id"],
            phase="note",
            action="observe",
            target={
                "kind": "host",
                "name": "synthetic",
                "identity": "synthetic-host",
            },
            summary="合成观察记录，无真实动作",
            evidence="合成本地协议已完成",
            authorization="隔离验证",
            rollback="无变更",
            outcome="no_action",
        )
        HouseOperations(store.database, clock=lambda: now[0]).record(delivery.run_id, record)
        return result

    monkeypatch.setattr(NativeReplyDelivery, "execute", recorded)
    assert tick(native)["outcome"] == "succeeded"
    run_id = latest(store.database)["id"]
    scope, events = NativeMessageStore(journal).inspect(run_id)
    assert not scope.message_ids and str(scope.house_alerts.event_ids[0]) == receipt["event_id"]
    assert events[-1].stop_confirmed is True
    page = store.list_events(str(policy.owner_id), str(policy.conversation_id))
    assert page["events"][0]["receipt"] == "合成值守回执，未执行任何处置。"
    before = requests(native)
    assert replay(store.database, directory, str(policy.owner_id), run_id)["outcome"] == "succeeded"
    assert requests(native) == before
    assert reply_report(native)["eligible"]
    stream = journal.list_streams()[0]["stream"]["id"]
    runtime = WorkRuntime(store.database, journal, lambda: now[0])
    assert archive(runtime, stream, reply_directory=directory)["archived"]
    with store.database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM messages").fetchone()[0] == 0
        assert (
            connection.execute("SELECT kind FROM shared_billing_admissions").fetchone()[0]
            == "reply"
        )
    home, workspace = journal.path.parent, journal.binding().cwd
    (home / "sessions").mkdir(mode=0o700)
    (home / "sessions/rollout.jsonl").write_text(
        json.dumps({"type": "session_meta", "payload": {"id": journal.binding().thread_id}}) + "\n"
    )
    with sqlite3.connect(home / "state_5.sqlite") as connection:
        connection.execute("CREATE TABLE threads(id TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO threads VALUES (?)", (journal.binding().thread_id,))
    git(workspace, "init", "--template=", "--initial-branch=main")
    (workspace / "work.txt").write_text("Synthetic house backup fixture\n")
    git(workspace, "add", "work.txt")
    commit(workspace, "Synthetic house backup fixture")
    root = directory.parent / ("house-paired-" + uuid4().hex)
    root.mkdir(mode=0o700)
    result = capture_generation(
        store.database,
        home,
        workspace,
        root / "archive",
        writers_stopped=True,
        reply_directory=directory,
    )
    report = rehearse_generation(root / "archive", root / "restored", result["manifest_sha256"])
    assert report["file_restore_verified"] and not report["automatic_resume"]
    copied = PrivateJournal(root / "restored/runtime", initialize=False, read_only=True)
    assert NativeMessageStore(copied).inspect(run_id) == (scope, events)
    with Database(root / "restored/business.sqlite3").snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM house_alert_receipts").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM house_operation_records").fetchone()[0] == 1
    assert requests(native) == before


def test_synthetic_money_refusal_then_same_event_succeeds_without_new_alert(
    queued_alert, monkeypatch
):
    native = start(queued_alert)
    _, store, _, now, _, receipt = queued_alert
    runtime = WorkRuntime(store.database, native[1], lambda: now[0])
    configure(runtime, str(queued_alert[2].owner_id), 0, 2, 1, True)
    original = DispatchStore.authorize_launch
    calls = []

    def expire_once(dispatch, ticket, **kwargs):
        calls.append(ticket.run_id)
        if len(calls) == 1:
            now[0] += 11
        return original(dispatch, ticket, **kwargs)

    monkeypatch.setattr(DispatchStore, "authorize_launch", expire_once)
    assert tick(native)["outcome"] == "cancelled"
    assert not any(item["method"] == "turn/start" for item in requests(native))
    with store.database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM execution_failures").fetchone()[0] == 0
    now[0] += 31
    store.receive(SECRET, uuid4(), observation(now[0]))
    assert tick(native)["outcome"] == "succeeded"
    assert sum(item["method"] == "turn/start" for item in requests(native)) == 1
    with store.database.snapshot() as connection:
        event = connection.execute("SELECT * FROM house_alert_events").fetchone()
        assert event["id"] == receipt["event_id"] and event["delivery_state"] == "completed"
        assert connection.execute("SELECT count(*) FROM house_alert_events").fetchone()[0] == 1


def test_slow_native_start_refreshes_money_before_one_real_send(queued_alert, monkeypatch):
    native = start(queued_alert)
    _, store, policy, now, _, _ = queued_alert
    configure(
        WorkRuntime(store.database, native[1], lambda: now[0]), str(policy.owner_id), 0, 2, 1, True
    )
    original = NativeReplyDelivery._authorize

    def slow_start(delivery, input_id):
        now[0] += 11
        return original(delivery, input_id)

    monkeypatch.setattr(NativeReplyDelivery, "_authorize", slow_start)
    assert tick(native)["outcome"] == "succeeded"
    assert sum(row["method"] == "turn/start" for row in requests(native)) == 1
    with store.database.snapshot() as connection:
        permit = connection.execute("SELECT * FROM shared_billing_admissions").fetchone()
        original_time = connection.execute(
            "SELECT observed_at FROM shared_billing_observations WHERE id=?",
            (permit["observation_id"],),
        ).fetchone()[0]
        assert permit["authorized_at"] - original_time == 11
        assert connection.execute("SELECT count(*) FROM execution_failures").fetchone()[0] == 0


def test_alert_uses_ordinary_native_policy_and_keeps_next_reply_unchanged(
    queued_alert, shared_reply, client
):
    from shared_billing_support import consumed

    native = start(queued_alert)
    assert tick(native)["outcome"] == "succeeded"
    resumes = [row["params"] for row in requests(native) if row["method"] == "thread/resume"]
    first = resumes[-1]
    assert first["sandbox"] == "workspace-write"
    assert first["approvalPolicy"] == "on-request"
    assert first["approvalsReviewer"] == "auto_review"
    _, _, policy, state = shared_reply
    state[policy.sources[0].key].update(consumed(queued_alert[3][0], 1))
    queued_alert[3][0] += 31
    native[3][0] = "auto-reply"
    send(client, native[0])
    ready(native[0])
    assert tick(native)["outcome"] == "succeeded"
    resumes = [row["params"] for row in requests(native) if row["method"] == "thread/resume"]
    assert resumes[-1] == first


def test_invalid_alert_receipt_does_not_fault_ordinary_reply_service(queued_alert):
    native = start(queued_alert)
    native[3][0] = "auto-house-invalid"
    assert tick(native)["outcome"] == "failed"
    with queued_alert[1].database.snapshot() as connection:
        row = connection.execute("SELECT delivery_state FROM house_alert_events").fetchone()
        assert row[0] == "blocked"
        assert (
            connection.execute(
                "SELECT fault_code FROM automatic_services WHERE kind='reply'"
            ).fetchone()[0]
            is None
        )
    assert not native[1].outstanding()


def test_unconfirmed_alert_stop_retains_occupancy_and_fault_protection(queued_alert, monkeypatch):
    from milo_home.errors import ApiError
    from milo_home.native_reply_process import NativeReplyProcess

    native = start(queued_alert)
    close = NativeReplyProcess.close

    def uncertain(process):
        assert close(process)
        return False

    monkeypatch.setattr(NativeReplyProcess, "close", uncertain)
    with pytest.raises(ApiError, match="needs_reconciliation"):
        tick(native)
    with queued_alert[1].database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM house_alert_receipts").fetchone()[0] == 0
        assert (
            connection.execute(
                "SELECT fault_code FROM automatic_services WHERE kind='reply'"
            ).fetchone()[0]
            == "needs_reconciliation"
        )
