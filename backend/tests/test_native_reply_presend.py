"""Native launch refusal and private-ledger failures never invent a delivery."""

import pytest
from test_native_reply_execution import native_reply_case as native_reply_case
from test_native_reply_execution import requests, tick
from test_reply_execution import latest, ready, send
from test_reply_readiness import preparation as preparation
from test_shared_billing_execution import shared_reply as shared_reply
from test_work_process import fake_units as fake_units

from milo_home.codex_journal import PrivateJournal
from milo_home.errors import ApiError
from milo_home.execution_control import execution_busy
from milo_home.native_messages import NativeMessageStore
from milo_home.native_reply_delivery import NativeReplyDelivery


def test_expired_money_callback_returns_original_message_before_native_claim(
    shared_reply, client, monkeypatch
):
    native, *_ = shared_reply
    case, journal, *_ = native
    database = case[0][0]
    authorize = NativeReplyDelivery._authorize
    calls = []

    def expire_once(delivery, input_id):
        calls.append(delivery.run_id)
        if len(calls) == 1:
            # Money expires at ten seconds; the dispatch lease is still valid.
            case[1][0] += 11
        return authorize(delivery, input_id)

    monkeypatch.setattr(NativeReplyDelivery, "_authorize", expire_once)
    send(client, case)
    ready(case)
    assert tick(native)["outcome"] == "cancelled"
    first = latest(database)
    assert NativeMessageStore(journal).inspect(first["id"]) is None
    assert not journal.outstanding()
    assert not any(item["method"] == "turn/start" for item in requests(native))
    with database.snapshot() as connection:
        assert not execution_busy(connection)
        incoming = connection.execute("SELECT id FROM messages WHERE role='visitor'").fetchone()[0]
        dispatch = connection.execute("SELECT * FROM wake_dispatches").fetchone()
        assert dispatch["abort_reason"] == "billing_closed"
        assert dispatch["launched_at"] is None and dispatch["settled_at"] is not None
        assert connection.execute("SELECT authorized_at FROM legacy_launches").fetchone()[0] is None
        permit = connection.execute("SELECT * FROM shared_billing_admissions").fetchone()
        assert permit["authorized_at"] is None and permit["reconciled_by"] is None
        assert (
            connection.execute("SELECT blocked_reason FROM wake_event_delivery").fetchone()[0]
            is None
        )
        assert (
            connection.execute(
                "SELECT fault_code FROM automatic_services WHERE kind='reply'"
            ).fetchone()[0]
            is None
        )
    case[1][0] += 31
    assert tick(native)["outcome"] == "succeeded"
    second = latest(database)
    assert second["id"] != first["id"]
    scope, events = NativeMessageStore(journal).inspect(second["id"])
    assert tuple(map(str, scope.message_ids)) == (incoming,)
    assert [event.kind for event in events] == ["sent", "accepted", "terminal", "stopped"]
    assert NativeMessageStore(journal).inspect(first["id"]) is None
    assert sum(item["method"] == "turn/start" for item in requests(native)) == 1
    with database.snapshot() as connection:
        permits = connection.execute(
            "SELECT * FROM shared_billing_admissions ORDER BY created_at"
        ).fetchall()
        assert len(permits) == 2
        assert permits[0]["authorized_at"] is None and permits[0]["reconciled_by"] is not None
        assert permits[1]["authorized_at"] is not None
        assert connection.execute("SELECT count(*) FROM message_reply_links").fetchone()[0] == 1
        assert (
            connection.execute("SELECT count(*) FROM messages WHERE role='visitor'").fetchone()[0]
            == 1
        )


@pytest.mark.parametrize("failure", ["claim", "sent", "intent"])
def test_private_commit_failure_before_rpc_keeps_original_money_and_does_not_send(
    shared_reply, client, monkeypatch, failure
):
    native, *_ = shared_reply
    case, journal, *_ = native
    database = case[0][0]
    if failure == "claim":

        def fail_claim(*args, **kwargs):
            raise OSError("synthetic claim commit failure")

        monkeypatch.setattr(NativeMessageStore, "claim", fail_claim)
    elif failure == "sent":
        original = NativeMessageStore.record

        def fail_sent(store, scope, event, **kwargs):
            if event.kind == "sent":
                raise OSError("synthetic sent commit failure")
            return original(store, scope, event, **kwargs)

        monkeypatch.setattr(NativeMessageStore, "record", fail_sent)
    else:
        original = PrivateJournal.record

        def fail_intent(store, stream_id, event):
            if event.get("kind") == "intent" and event["request"]["method"] == "turn/start":
                raise OSError("synthetic turn intent commit failure")
            return original(store, stream_id, event)

        monkeypatch.setattr(PrivateJournal, "record", fail_intent)
    send(client, case)
    ready(case)
    with pytest.raises(ApiError, match="needs_reconciliation"):
        tick(native)
    first = latest(database)
    assert not any(item["method"] == "turn/start" for item in requests(native))
    with database.snapshot() as connection:
        permit = connection.execute("SELECT * FROM shared_billing_admissions").fetchone()
        assert permit["authorized_at"] is not None and permit["reconciled_by"] is None
        assert (
            connection.execute("SELECT launched_at FROM wake_dispatches").fetchone()[0] is not None
        )
        assert execution_busy(connection)
    saved = NativeMessageStore(journal).inspect(first["id"])
    assert (saved is None) == (failure == "claim")
    if saved is not None:
        assert not any(event.kind == "accepted" for event in saved[1])
    before = requests(native)
    assert tick(native)["outcome"] == "service_disabled_or_faulted"
    assert requests(native) == before
