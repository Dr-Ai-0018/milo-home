import json
import sqlite3
import time
from uuid import UUID, uuid4

import pytest
from test_native_reply_execution import native_reply_case as native_reply_case
from test_native_reply_execution import requests, tick
from test_reply_execution import ready, send
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

from milo_home.codex_rpc import ProtocolError
from milo_home.dispatch import DispatchStore
from milo_home.errors import ApiError
from milo_home.execution_lock import execution_lock
from milo_home.historical_reply_permits import read_permit
from milo_home.native_messages import NativeMessageStore
from milo_home.reply_recovery import recover, replay
from milo_home.reply_scope import ReplyScope
from milo_home.runs import RunStore


@pytest.fixture
def historical(client, native_reply_case, monkeypatch):
    case, journal, *_ = native_reply_case
    database, owner, _, _, directory, *_ = case[0]
    send(client, case)
    ready(case)
    dispatch = DispatchStore(database, lambda: case[1][0], scope=ReplyScope(owner))
    ticket = dispatch.reserve()
    store = RunStore(database, lambda: case[1][0])
    assert dispatch.authorize_launch(ticket)
    assert store.authorize_launch(ticket.run_id)
    assert store.started(ticket.run_id)
    store.finish_failed(ticket.run_id, "execution_failed")
    dispatch.reconcile()
    with database.connect(write=True) as connection:
        message = connection.execute("SELECT message_id FROM run_messages").fetchone()[0]
        connection.execute("DELETE FROM message_intake WHERE message_id=?", (message,))
    base = directory / ticket.run_id / "rootfs/runtime"
    base.mkdir(parents=True)
    (base / "answer.json").write_text(
        json.dumps({"replies": [{"message_id": message, "body": "旧隔离答复，不采用"}]})
    )
    monkeypatch.setattr("milo_home.historical_reply_evidence.unit_empty", lambda _: True)
    selection = {"original_id": ticket.run_id, "message_id": message}
    inspected = tick(native_reply_case, historical_reply=selection)
    selection.update(permit_id=str(uuid4()), evidence_digest=inspected["evidence_digest"])
    return native_reply_case, selection, inspected


def protected(database, original):
    with database.snapshot() as connection:
        return {
            table: [tuple(r) for r in connection.execute(query, parameters)]
            for table, query, parameters in [
                ("run", "SELECT * FROM runs WHERE id=?", (original,)),
                ("dispatch", "SELECT * FROM wake_dispatches WHERE run_id=?", (original,)),
                ("delivery", "SELECT * FROM wake_event_delivery", ()),
                ("mapping", "SELECT * FROM run_messages WHERE run_id=?", (original,)),
            ]
        }


def test_new_native_compensation_is_unique_visible_and_preserves_failure(historical, client):
    native, selection, inspected = historical
    case, journal, *_ = native
    database = case[0][0]
    before = protected(database, selection["original_id"])
    assert inspected["evidence"]["candidate_reused"] is False
    native[3][0] = "auto-reply-image"
    result = tick(native, historical_reply=selection)
    assert result["outcome"] == "succeeded"
    assert protected(database, selection["original_id"]) == before
    assert client.get("/api/threads").json()[0]["pending_count"] == 0
    scope, events = NativeMessageStore(journal).inspect(result["run_id"])
    assert str(scope.historical_reply.permit_id) == selection["permit_id"]
    assert scope.message_ids == (UUID(selection["message_id"]),)
    assert [e.kind for e in events] == ["sent", "accepted", "terminal", "stopped"]
    recorded = requests(native)
    start = next(r for r in recorded if r["method"] == "turn/start")
    prompt = start["params"]["input"][0]["text"]
    payload = json.loads(prompt.rsplit("\n", 1)[-1])
    assert payload["source"] == "administrator_authorized_historical_reply"
    assert "不是访客今天新发" in prompt and "自然承认时间已过去" in prompt
    assert payload["selected"][0]["id"] == selection["message_id"]
    assert "旧隔离答复，不采用" not in prompt
    assert tick(native, historical_reply=selection)["run_id"] == result["run_id"]
    assert requests(native) == recorded
    with database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM message_reply_links").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM message_decisions").fetchone()[0] == 1
    with NativeMessageStore(journal)._connect(write=True) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute("DELETE FROM historical_reply_permits")


@pytest.mark.parametrize(
    "mode", ["different_key", "changed_evidence", "body_already_published", "sealed"]
)
def test_conflicts_fail_before_any_model_call(historical, mode):
    native, selection, _ = historical
    database = native[0][0][0]
    if mode == "different_key":
        assert tick(native, historical_reply=selection)["outcome"] == "succeeded"
        selection = selection | {"permit_id": str(uuid4())}
    elif mode == "changed_evidence":
        selection = selection | {"evidence_digest": "0" * 64}
    elif mode == "body_already_published":
        with database.connect(write=True) as connection:
            row = connection.execute("SELECT * FROM messages LIMIT 1").fetchone()
            connection.execute(
                "INSERT INTO messages(id,thread_id,sequence,role,body,in_reply_to,run_id,"
                "created_at,conversation_id) VALUES (?,?,2,'milo',?,?,?, ?,?)",
                (
                    str(uuid4()),
                    row["thread_id"],
                    "旧隔离答复，不采用",
                    row["id"],
                    selection["original_id"],
                    row["created_at"],
                    row["conversation_id"],
                ),
            )
    else:
        with database.connect(write=True) as connection:
            connection.execute(
                "INSERT INTO reply_execution_results VALUES (?,?,?,?)",
                (selection["original_id"], 1, "synthetic", "{}"),
            )
    count = len(requests(native)) if native[2].exists() else 0
    with pytest.raises(ProtocolError):
        tick(native, historical_reply=selection)
    assert (len(requests(native)) if native[2].exists() else 0) == count


def test_permit_key_cannot_change_message_or_evidence(historical):
    native, selection, _ = historical
    tick(native, historical_reply=selection)
    with pytest.raises(ProtocolError, match="reused"):
        tick(native, historical_reply=selection | {"message_id": str(uuid4())})


@pytest.mark.parametrize("phase", ["before", "after"])
def test_cross_store_crash_never_reexecutes_even_after_recovery(historical, monkeypatch, phase):
    native, selection, _ = historical
    database, owner, _, _, directory, *_ = native[0][0]
    from milo_home.historical_reply_permits import save_permit

    def crash(*args, **kwargs):
        if phase == "after":
            save_permit(*args, **kwargs)
        raise OSError("synthetic interruption around permit commit")

    monkeypatch.setattr("milo_home.historical_reply.save_permit", crash)
    with pytest.raises(OSError):
        tick(native, historical_reply=selection)
    assert not native[2].exists()
    prior = read_permit(NativeMessageStore(native[1]), permit_id=selection["permit_id"])
    if phase == "before":
        with pytest.raises(ProtocolError):
            tick(native, historical_reply=selection)
        assert not native[2].exists()
        return
    assert tick(native, historical_reply=selection)["run_id"] == prior["run_id"]
    assert not native[2].exists()
    monkeypatch.setattr(
        "milo_home.reply_recovery.Worker._recover_locked",
        lambda self, run: self.store.finish_failed(run["id"], "interrupted"),
    )
    recover(database, directory, owner, prior["run_id"])
    with pytest.raises(ProtocolError):
        tick(native, historical_reply=selection | {"permit_id": str(uuid4())})
    assert not native[2].exists()


def test_publication_interruption_uses_original_sealed_result_only(historical, monkeypatch):
    native, selection, _ = historical
    database, owner, _, _, directory, *_ = native[0][0]
    with database.connect(write=True) as connection:
        connection.execute(
            "CREATE TRIGGER fail_publish BEFORE INSERT ON messages "
            "WHEN NEW.role='milo' BEGIN SELECT RAISE(ABORT,'synthetic'); END"
        )
    with pytest.raises(ApiError, match="publication_pending"):
        tick(native, historical_reply=selection)
    permit = read_permit(NativeMessageStore(native[1]), permit_id=selection["permit_id"])
    count = len(requests(native))
    assert tick(native, historical_reply=selection)["run_id"] == permit["run_id"]
    with database.connect(write=True) as connection:
        connection.execute("DROP TRIGGER fail_publish")
    monkeypatch.setattr("milo_home.reply_recovery.unit_empty", lambda _: True)
    monkeypatch.setattr("milo_home.native_reply_recovery.stop_family", lambda _: True)
    assert replay(database, directory, owner, permit["run_id"])["outcome"] == "succeeded"
    assert replay(database, directory, owner, permit["run_id"])["outcome"] == "succeeded"
    assert len(requests(native)) == count


def test_existing_host_lock_refuses_concurrent_compensation(historical):
    native, selection, _ = historical
    database = native[0][0][0]
    with execution_lock(database):
        with pytest.raises(ApiError, match="worker_busy"):
            tick(native, historical_reply=selection)
    assert not native[2].exists()


def test_inspection_has_no_business_or_native_writes(historical):
    native, selection, _ = historical
    database = native[0][0][0]
    with database.snapshot() as connection:
        before = list(connection.iterdump())
    files = {p: p.read_bytes() for p in native[1].path.parent.iterdir() if p.is_file()}
    report = tick(native, historical_reply={k: selection[k] for k in ("original_id", "message_id")})
    assert report["evidence_digest"] == selection["evidence_digest"]
    with database.snapshot() as connection:
        assert list(connection.iterdump()) == before
    assert {p: p.read_bytes() for p in files} == files
    assert not native[2].exists()


@pytest.mark.parametrize("scenario", ["auto-reply-no-reply", "auto-reply-reception"])
def test_compensation_cannot_dispose_without_actual_reply_or_change_arrangements(
    historical, scenario
):
    native, selection, _ = historical
    native[3][0] = scenario
    result = tick(native, historical_reply=selection)
    assert result["outcome"] == "failed"
    assert tick(native, historical_reply=selection)["run_id"] == result["run_id"]
    assert sum(r["method"] == "turn/start" for r in requests(native)) == 1
    with native[0][0][0].snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM message_decisions").fetchone()[0] == 0


def test_lost_acceptance_keeps_unknown_and_never_resends(historical, monkeypatch):
    from milo_home.codex_rpc import StdioRpc

    native, selection, _ = historical
    native[3][0] = "auto-reply-lost"

    def limited(*args, **kwargs):
        kwargs["deadline"] = time.monotonic() + 0.5
        return StdioRpc(*args, **kwargs)

    monkeypatch.setattr("milo_home.native_reply_process.StdioRpc", limited)
    with pytest.raises(ApiError, match="needs_reconciliation"):
        tick(native, historical_reply=selection)
    assert (
        tick(native, historical_reply=selection)["outcome"] == "historical_reply_already_recorded"
    )
    assert sum(r["method"] == "turn/start" for r in requests(native)) == 1
    assert native[1].outstanding()


def test_new_message_still_uses_normal_reply_after_compensation(historical, client):
    native, selection, _ = historical
    assert tick(native, historical_reply=selection)["outcome"] == "succeeded"
    send(client, native[0])
    ready(native[0])
    assert tick(native)["outcome"] == "succeeded"
    assert client.get("/api/threads").json()[0]["pending_count"] == 0
    assert sum(r["method"] == "turn/start" for r in requests(native)) == 2


def test_historical_permit_and_reply_survive_supported_runtime_restore(historical):
    from milo_home.codex_journal import PrivateJournal
    from milo_home.runtime_evidence_backup import capture_runtime, rehearse_runtime

    native, selection, _ = historical
    assert tick(native, historical_reply=selection)["outcome"] == "succeeded"
    root = native[1].path.parent.parent
    before = read_permit(NativeMessageStore(native[1]), permit_id=selection["permit_id"])
    captured = capture_runtime(native[1].path.parent, root / "archive", writers_stopped=True)
    report = rehearse_runtime(root / "archive", root / "restored", captured["manifest_sha256"])
    assert report["restore_verified"] and not report["automatic_resume"]
    restored = PrivateJournal(root / "restored", initialize=False, read_only=True)
    assert read_permit(NativeMessageStore(restored), permit_id=selection["permit_id"]) == before


def test_revoked_native_authority_cannot_compensate(historical):
    from milo_home.work_access import WorkAccess

    native, selection, _ = historical
    database, owner, *_ = native[0][0]
    WorkAccess(database, lambda: native[0][1][0]).revoke(owner)
    with pytest.raises((ProtocolError, ApiError)):
        tick(native, historical_reply=selection)
    assert not native[2].exists()
