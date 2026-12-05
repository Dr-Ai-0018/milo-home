"""A rejected reservation may retire only when every launch indicator is absent."""

from types import SimpleNamespace

import pytest
from shared_billing_support import consumed, run, setup
from test_native_reply_execution import native_reply_case as native_reply_case
from test_native_reply_execution import tick
from test_reply_execution import ready, send
from test_reply_readiness import preparation as preparation
from test_shared_billing import billed as billed
from test_work_process import fake_units as fake_units

from milo_home.dispatch import DispatchStore
from milo_home.execution_control import execution_busy
from milo_home.execution_lock import execution_lock
from milo_home.native_messages import NativeMessageStore
from milo_home.reply_billing_abort import retire_unlaunched
from milo_home.shared_billing_store import SharedBillingStore
from milo_home.worker import Worker


@pytest.mark.parametrize("change", ["limit", "expired"])
def test_gate_closing_after_dispatch_retires_queue_without_process_or_service_fault(
    native_reply_case,
    client,
    monkeypatch,
    change,
):
    case = native_reply_case[0]
    database = case[0][0]
    money, policy, state, reader = setup(
        database, lambda: case[1][0], credential="synthetic-private-file-key"
    )
    monkeypatch.setattr("milo_home.shared_billing.read_snapshot", reader)
    original = DispatchStore.reserve

    def reserve_then_close(store, timeout):
        ticket = original(store, timeout)
        assert ticket is not None
        if change == "expired":
            case[1][0] += 11
        else:
            state[policy.sources[1].key].update(consumed(case[1][0], 50000000))
            with database.snapshot() as connection:
                from milo_home.shared_billing_store import configuration

                row = configuration(connection)
            SharedBillingStore(database).observe(
                row, [reader(source) for source in policy.sources], case[1][0], "gpt-6.2-sol"
            )
        return ticket

    monkeypatch.setattr(DispatchStore, "reserve", reserve_then_close)
    send(client, case)
    ready(case)
    assert tick(native_reply_case)["outcome"] == "cancelled"
    assert not native_reply_case[2].exists()
    assert not native_reply_case[1].outstanding()
    with database.snapshot() as connection:
        assert not execution_busy(connection)
        dispatch = connection.execute("SELECT * FROM wake_dispatches").fetchone()
        assert dispatch["launched_at"] is None and dispatch["settled_at"] is not None
        assert dispatch["abort_reason"] == "billing_closed"
        assert (
            connection.execute(
                "SELECT fault_code FROM automatic_services WHERE kind='reply'"
            ).fetchone()[0]
            is None
        )
        assert (
            connection.execute("SELECT count(*) FROM shared_billing_admissions").fetchone()[0] == 0
        )


@pytest.mark.parametrize(
    "evidence", ["running", "dispatch", "legacy", "pulse", "route", "stream", "message"]
)
def test_retirement_never_erases_a_possible_launch(billed, tmp_path, monkeypatch, evidence):
    database, now, _, _, _, _ = billed
    identity = run(database, now[0])
    worker = Worker(database, runtime=tmp_path, clock=lambda: now[0])
    with database.connect(write=True) as connection:
        if evidence == "running":
            connection.execute("UPDATE runs SET status='running',started_at=?", (now[0],))
        elif evidence == "dispatch":
            connection.execute(
                "INSERT INTO wake_dispatches(run_id,token_hash,lease_until,launched_at) "
                "VALUES (?,?,?,?)",
                (identity, "a" * 64, now[0] + 30, now[0]),
            )
        elif evidence == "legacy":
            connection.execute("INSERT INTO legacy_launches VALUES (?,?)", (identity, now[0]))
        elif evidence == "pulse":
            connection.execute(
                "INSERT INTO run_activity VALUES (?,?,?,?,0)", (identity, "b" * 64, now[0], now[0])
            )
    if evidence == "route":
        base = worker._base(identity)
        base.mkdir()
        (base / "native-reply.required").write_text("1\n")
    if evidence in {"stream", "message"}:
        worker.native_runtime = SimpleNamespace(
            _identity=lambda lease: None,
            journal=SimpleNamespace(
                path=tmp_path / "native-journal.sqlite3",
                list_streams=lambda **kwargs: ["recorded"] if evidence == "stream" else [],
            ),
        )
        monkeypatch.setattr(NativeMessageStore, "inspect", lambda self, identity: ("saved", []))
    with execution_lock(database) as lease:
        assert not retire_unlaunched(
            worker, identity, lease=lease, reason="shared_billing_unavailable"
        )
    with database.snapshot() as connection:
        row = connection.execute("SELECT * FROM runs WHERE id=?", (identity,)).fetchone()
        assert row["ended_at"] is None
        assert row["status"] == ("running" if evidence == "running" else "queued")
