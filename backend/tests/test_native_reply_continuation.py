import json

import pytest
from test_native_reply_execution import native_reply_case as native_reply_case
from test_native_reply_execution import requests, tick
from test_reply_execution import latest, ready, send
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

from milo_home.codex_rpc import ProtocolError
from milo_home.errors import ApiError
from milo_home.native_messages import NativeMessageStore
from milo_home.reply_recovery import recover
from milo_home.worker import Worker


def test_image_lifecycle_and_recoverable_tool_failure_do_not_fault_reply(client, native_reply_case):
    case = native_reply_case[0]
    native_reply_case[3][0] = "auto-reply-image"
    send(client, case, 2)
    ready(case)
    assert tick(native_reply_case)["outcome"] == "succeeded"
    with case[0][0].snapshot() as connection:
        assert (
            connection.execute(
                "SELECT fault_code FROM automatic_services WHERE kind='reply'"
            ).fetchone()[0]
            is None
        )


def test_explicit_continuation_keeps_original_ledger_and_does_not_resend_body(
    client,
    native_reply_case,
    monkeypatch,
):
    case, journal, _, scenario, _ = native_reply_case
    database, owner, _, _, directory, *_ = case[0]
    scenario[0] = "auto-reply-protocol-failure"
    send(client, case, 2)
    ready(case)
    with pytest.raises(ApiError, match="needs_reconciliation"):
        tick(native_reply_case)
    original = latest(database)
    links = NativeMessageStore(journal)
    prior = links.inspect(original["id"])
    assert [e.kind for e in prior[1]] == ["sent", "accepted", "stopped"]
    monkeypatch.setattr("milo_home.native_reply_recovery.stop_family", lambda _: True)
    monkeypatch.setattr(
        "milo_home.reply_recovery.Worker",
        lambda database, runtime: Worker(database, runtime=runtime, clock=lambda: case[1][0]),
    )
    recover(database, directory, owner, original["id"])
    before = links.path.read_bytes()
    with database.snapshot() as connection:
        old_delivery = [tuple(r) for r in connection.execute("SELECT * FROM wake_event_delivery")]
    scenario[0] = "auto-reply-image"
    result = tick(native_reply_case, continuation_from=original["id"])
    assert result["outcome"] == "succeeded"
    assert links.inspect(original["id"]) == prior
    assert links.path.read_bytes() != before
    scope, events = links.inspect(result["run_id"])
    assert str(scope.continuation_from) == original["id"]
    assert scope.message_ids == prior[0].message_ids
    assert [e.kind for e in events] == ["sent", "accepted", "terminal", "stopped"]
    payload = json.loads(
        [r for r in requests(native_reply_case) if r["method"] == "turn/start"][-1]["params"][
            "input"
        ][0]["text"].rsplit("\n", 1)[-1]
    )
    assert payload["source"] == "administrator_authorized_reply_continuation"
    assert all("body" not in row for row in payload["selected"])
    count = len(requests(native_reply_case))
    repeated = tick(native_reply_case, continuation_from=original["id"])
    assert repeated["outcome"] == "continuation_already_recorded"
    assert repeated["run_id"] == result["run_id"]
    assert len(requests(native_reply_case)) == count
    with database.snapshot() as connection:
        assert [
            tuple(r) for r in connection.execute("SELECT * FROM wake_event_delivery")
        ] == old_delivery
        assert (
            connection.execute("SELECT count(*) FROM messages WHERE role='milo'").fetchone()[0] == 2
        )
        assert connection.execute("SELECT count(*) FROM message_reply_links").fetchone()[0] == 2
    assert not journal.outstanding()


def test_success_cannot_be_continued(client, native_reply_case):
    case = native_reply_case[0]
    send(client, case)
    ready(case)
    assert tick(native_reply_case)["outcome"] == "succeeded"
    original = latest(case[0][0])
    count = len(requests(native_reply_case))
    with pytest.raises(ProtocolError, match="Only a confirmed failed reply"):
        tick(native_reply_case, continuation_from=original["id"])
    assert len(requests(native_reply_case)) == count


def test_shared_work_path_accepts_image_lifecycle(native_reply_case):
    from test_work_choice_native import setup_work

    _, owner, runtime, launcher, tasks, task = setup_work(native_reply_case, "auto-work-image")
    _, result = launcher.run_task(owner, task["id"], 60, credential="synthetic-private-file-key")
    assert result.outcome == "completed" and result.turns == 1
    assert tasks.get(owner, task["id"])["decision"]["state"] == "accepted"
    assert not runtime.journal.outstanding()


def test_unknown_acceptance_cannot_be_continued(client, native_reply_case, monkeypatch):
    from test_native_reply_recovery import lost_acceptance

    original = lost_acceptance(client, native_reply_case, monkeypatch)
    count = len(requests(native_reply_case))
    with pytest.raises(ProtocolError, match="Only a confirmed failed reply"):
        tick(native_reply_case, continuation_from=original["id"])
    assert len(requests(native_reply_case)) == count
