"""Fair queue and frozen machine observations retain the existing execution gates."""

from uuid import uuid4

import pytest
from test_house_alert_intake import SECRET, observation
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_shared_billing_execution import shared_reply as shared_reply
from test_work_process import fake_units as fake_units

from milo_home.dispatch import DispatchStore
from milo_home.house_alert_input import native_input
from milo_home.house_alert_models import AlertPolicy, HouseAlertResult
from milo_home.house_alert_queue import candidate, saved_context
from milo_home.house_alert_store import HouseAlertStore
from milo_home.reply_scope import ReplyScope
from milo_home.runs import RunStore


@pytest.fixture
def queued_alert(shared_reply, monkeypatch):
    native, *_ = shared_reply
    old = native[0]
    database, owner, *_ = old[0]
    now = old[1]
    store = HouseAlertStore(database, clock=lambda: now[0])
    policy = AlertPolicy(
        owner_id=owner,
        conversation_id=uuid4(),
        enabled=True,
        wake_enabled=True,
        targets=[{"source_id": "host-cpu", "target_id": "host"}],
    )
    store.configure(policy, SECRET, 0)
    receipt, _ = store.receive(SECRET, uuid4(), observation(now[0]))
    dispatch = DispatchStore(
        database, lambda: now[0], scope=ReplyScope(owner), include_revisits=True
    )
    return native, store, policy, now, dispatch, receipt


def test_alarm_uses_no_visitor_message_and_freezes_fresh_observation(queued_alert):
    native, store, policy, now, dispatch, receipt = queued_alert
    original = now[0]
    now[0] += 300
    store.receive(SECRET, uuid4(), observation(now[0], summary="最新有效观察"))
    ticket = dispatch.reserve(60)
    assert ticket is not None
    snapshot = RunStore(store.database).snapshot(ticket.run_id, include_history=False)
    assert snapshot["selected"] == []
    assert snapshot["observations"][0]["observation"]["observed_at"] == now[0] > original
    assert snapshot["observations"][0]["event_id"] == receipt["event_id"]
    prompt = native_input(snapshot, str(policy.owner_id))
    assert '"source": "restricted_house_alert_observations"' in prompt
    assert '"execute_actions": "existing_owner_authorization_only"' in prompt
    with store.database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM messages").fetchone()[0] == 0
        context = saved_context(connection, ticket.run_id)
        assert tuple(map(str, context.event_ids)) == (receipt["event_id"],)


def test_presend_schedule_abort_returns_same_event_with_bounded_retry(queued_alert):
    _, store, policy, now, dispatch, receipt = queued_alert
    ticket = dispatch.reserve(60)
    with store.database.connect(write=True) as connection:
        connection.execute("UPDATE schedule_state SET paused=1 WHERE id=1")
    assert not dispatch.authorize_launch(
        ticket, authorize=lambda *_: pytest.fail("Closed schedule")
    )
    runs = RunStore(store.database, lambda: now[0])
    runs.finish_failed(ticket.run_id, "interrupted")
    dispatch.reconcile()
    with store.database.connect(write=True) as connection:
        connection.execute("UPDATE schedule_state SET paused=0 WHERE id=1")
    now[0] += 31
    store.receive(SECRET, uuid4(), observation(now[0]))
    with store.database.snapshot() as connection:
        selected = candidate(connection, str(policy.owner_id), now[0])
        assert selected["key"] == "house:" + receipt["event_id"]
        row = connection.execute("SELECT * FROM wake_dispatches").fetchone()
        assert row["launched_at"] is None
    second = dispatch.reserve(60)
    assert second is not None and second.run_id != ticket.run_id


def test_real_attempt_failure_blocks_without_new_event_or_replay(queued_alert):
    _, store, policy, now, dispatch, _ = queued_alert
    ticket = dispatch.reserve(60)
    with store.database.connect(write=True) as connection:
        connection.execute("UPDATE wake_dispatches SET launched_at=?", (now[0],))
    RunStore(store.database, lambda: now[0]).finish_failed(ticket.run_id, "execution_failed")
    dispatch.reconcile()
    now[0] += 60
    store.receive(SECRET, uuid4(), observation(now[0]))
    with store.database.snapshot() as connection:
        assert candidate(connection, str(policy.owner_id), now[0]) is None
        assert (
            connection.execute("SELECT delivery_state FROM house_alert_events").fetchone()[0]
            == "blocked"
        )


def test_recovery_supersedes_pending_anomaly_before_any_model(queued_alert):
    _, store, policy, now, dispatch, _ = queued_alert
    now[0] += 60
    recovery, _ = store.receive(SECRET, uuid4(), observation(now[0], "normal"))
    dispatch.reconcile()
    with store.database.snapshot() as connection:
        assert recovery["event_id"] is not None
        assert candidate(connection, str(policy.owner_id), now[0]) is None
        assert connection.execute("SELECT count(*) FROM runs").fetchone()[0] == 0


def test_money_refusal_never_marks_dispatch_as_launched(queued_alert):
    _, store, _, now, dispatch, _ = queued_alert
    ticket = dispatch.reserve(60)
    assert not dispatch.authorize_launch(ticket, authorize=lambda *_: False)
    with store.database.snapshot() as connection:
        assert connection.execute("SELECT launched_at FROM wake_dispatches").fetchone()[0] is None
        assert connection.execute("SELECT authorized_at FROM legacy_launches").fetchone()[0] is None
    RunStore(store.database, lambda: now[0]).finish_failed(ticket.run_id, "interrupted")
    dispatch.reconcile()
    with store.database.snapshot() as connection:
        assert (
            connection.execute("SELECT delivery_state FROM house_alert_events").fetchone()[0]
            == "pending"
        )


def test_recovery_after_claim_refuses_old_anomaly_before_money_authorization(queued_alert):
    _, store, _, now, dispatch, _ = queued_alert
    ticket = dispatch.reserve(60)
    now[0] += 1
    store.receive(SECRET, uuid4(), observation(now[0], "normal"))
    assert not dispatch.authorize_launch(
        ticket, authorize=lambda *_: pytest.fail("Superseded observation must not spend")
    )
    with store.database.snapshot() as connection:
        row = connection.execute("SELECT * FROM wake_dispatches").fetchone()
        assert row["launched_at"] is None
        assert row["abort_reason"] == "scope_changed"


def test_machine_result_cannot_schedule_or_claim_another_event(queued_alert):
    _, _, _, _, _, receipt = queued_alert
    result = HouseAlertResult(
        version=3, source="house_alerts", event_ids=[receipt["event_id"]], body=None
    )
    result.require_scope([receipt["event_id"]])
    with pytest.raises(ValueError):
        result.require_scope([uuid4()])
    with pytest.raises(ValueError):
        HouseAlertResult.model_validate({**result.model_dump(), "reception": {"mode": "available"}})


def test_alert_deadline_is_capped_without_changing_ordinary_reply_budget(queued_alert):
    _, store, _, now, dispatch, _ = queued_alert
    ticket = dispatch.reserve(3600)
    with store.database.snapshot() as connection:
        row = connection.execute("SELECT * FROM runs WHERE id=?", (ticket.run_id,)).fetchone()
        assert row["deadline_at"] - now[0] == 300


def test_continuing_incident_with_new_observation_can_wake_after_heartbeat_gap(queued_alert):
    _, store, policy, now, dispatch, receipt = queued_alert
    now[0] += 601
    dispatch.reconcile()
    with store.database.snapshot() as connection:
        assert candidate(connection, str(policy.owner_id), now[0]) is None
    store.receive(SECRET, uuid4(), observation(now[0]))
    dispatch.reconcile()
    with store.database.snapshot() as connection:
        assert candidate(connection, str(policy.owner_id), now[0])["key"] == (
            "house:" + receipt["event_id"]
        )


def test_wakeup_requires_enabled_common_money_gate(queued_alert, shared_reply):
    from milo_home.shared_billing_store import SharedBillingStore

    _, store, policy, now, _, _ = queued_alert
    money_policy = shared_reply[2].model_copy(update={"enabled": False})
    SharedBillingStore(store.database).configure(money_policy, 1, now[0])
    with pytest.raises(ValueError, match="registered shared dollar gate"):
        store.configure(policy, SECRET, 1)
    with store.database.snapshot() as connection:
        assert candidate(connection, str(policy.owner_id), now[0]) is None


def test_unverified_executor_blocks_even_previously_saved_wakeup(queued_alert, monkeypatch):
    _, store, policy, now, dispatch, _ = queued_alert
    ticket = dispatch.reserve(60)
    monkeypatch.setattr("milo_home.house_alert_capabilities.wakeup_available", lambda: False)
    monkeypatch.setattr("milo_home.house_alert_queue.wakeup_available", lambda: False)
    assert not dispatch.authorize_launch(
        ticket, authorize=lambda *_: pytest.fail("No billing authorization for unsupported tools")
    )
    with store.database.snapshot() as connection:
        assert candidate(connection, str(policy.owner_id), now[0]) is None
        assert connection.execute("SELECT count(*) FROM house_alert_events").fetchone()[0] == 1
