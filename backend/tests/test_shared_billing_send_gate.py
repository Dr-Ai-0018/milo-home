"""Latest retained monthly facts gate dispatch before any native process exists."""

from uuid import uuid4

import pytest
from shared_billing_support import consumed
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_execution import ready, send
from test_reply_readiness import preparation as preparation
from test_shared_billing_execution import shared_reply as shared_reply
from test_work_process import fake_units as fake_units

from milo_home.activity_billing_models import month_at
from milo_home.dispatch import DispatchStore
from milo_home.reply_scope import ReplyScope
from milo_home.runs import RunStore
from milo_home.shared_billing_permits import reserve
from milo_home.shared_billing_store import SharedBillingStore


@pytest.fixture
def reserved_reply(shared_reply, client):
    native, money, policy, state = shared_reply
    case = native[0]
    database, owner, *_ = case[0]
    now = case[1]
    send(client, case)
    ready(case)
    money.prepare("synthetic-private-file-key", "gpt-6.2-sol")
    dispatch = DispatchStore(database, lambda: now[0], scope=ReplyScope(owner))
    ticket = dispatch.reserve(60)
    assert ticket is not None
    with database.connect(write=True) as connection:
        reserve(connection, money, "reply", ticket.run_id, now[0])
    return native, money, policy, state, dispatch, ticket


def authorize_reserved(reserved_reply):
    native, _, _, _, dispatch, ticket = reserved_reply
    case = native[0]
    store = RunStore(case[0][0], lambda: case[1][0])
    return dispatch.authorize_launch(
        ticket,
        authorize=lambda connection, now: store.authorize_in_transaction(
            connection, ticket.run_id, now
        ),
    )


def require_no_execution(reserved_reply):
    native, _, _, _, _, ticket = reserved_reply
    database = native[0][0][0]
    assert not native[2].exists()
    assert not native[1].list_streams()
    with database.snapshot() as connection:
        row = connection.execute(
            "SELECT * FROM wake_dispatches WHERE run_id=?", (ticket.run_id,)
        ).fetchone()
        assert row["launched_at"] is None and row["abort_reason"] == "billing_closed"
        assert (
            connection.execute(
                "SELECT authorized_at FROM legacy_launches WHERE run_id=?", (ticket.run_id,)
            ).fetchone()[0]
            is None
        )
        permit = connection.execute(
            "SELECT * FROM shared_billing_admissions WHERE execution_id=?", (ticket.run_id,)
        ).fetchone()
        assert permit["authorized_at"] is None and permit["reconciled_by"] is None
        assert connection.execute("SELECT count(*) FROM run_activity").fetchone()[0] == 0


def test_new_complete_observation_at_limit_closes_existing_fresh_dispatch(reserved_reply):
    native, money, policy, state, _, _ = reserved_reply
    database = native[0][0][0]
    now = native[0][1][0]
    state[policy.sources[1].key].update(consumed(now, policy.monthly_limit_quota))
    later = SharedBillingStore(database).observe(
        money.row, [money.reader(source) for source in policy.sources], now, "gpt-6.2-sol"
    )
    assert later > money.observation_id
    assert not authorize_reserved(reserved_reply)
    require_no_execution(reserved_reply)


@pytest.mark.parametrize("damage", ["missing", "extra", "wrong_source"])
def test_send_requires_exact_current_month_source_coverage(reserved_reply, damage):
    native, _, policy, _, _, _ = reserved_reply
    database = native[0][0][0]
    now = native[0][1][0]
    with database.connect(write=True) as connection:
        if damage == "missing":
            connection.execute(
                "UPDATE shared_billing_months SET month='2000-01' WHERE source_key=?",
                (policy.sources[1].key,),
            )
        elif damage == "wrong_source":
            connection.execute(
                "UPDATE shared_billing_months SET source_key='unregistered:999' WHERE source_key=?",
                (policy.sources[1].key,),
            )
        else:
            connection.execute(
                "INSERT INTO shared_billing_months VALUES (?,?,0,0,0,?)",
                ("unregistered:999", month_at(now), now),
            )
    assert not authorize_reserved(reserved_reply)
    require_no_execution(reserved_reply)


def test_send_ignores_only_its_own_pending_admission(reserved_reply):
    native, _, _, _, _, ticket = reserved_reply
    assert authorize_reserved(reserved_reply)
    assert not native[2].exists() and not native[1].list_streams()
    with native[0][0][0].snapshot() as connection:
        assert (
            connection.execute(
                "SELECT authorized_at FROM shared_billing_admissions WHERE execution_id=?",
                (ticket.run_id,),
            ).fetchone()[0]
            is not None
        )


def test_another_pending_admission_closes_send_without_releasing_either(reserved_reply):
    native, money, _, _, _, _ = reserved_reply
    database = native[0][0][0]
    now = native[0][1][0]
    other = str(uuid4())
    with database.connect(write=True) as connection:
        connection.execute(
            "INSERT INTO runs(id,thread_id,status,created_at,deadline_at,unit_name,ended_at) "
            "VALUES (?,?,'failed',?,?,?,?)",
            (other, native[0][0][2], now, now + 60, "milo-reply-" + other, now),
        )
        connection.execute(
            "INSERT INTO shared_billing_admissions "
            "(kind,execution_id,reply_run_id,source_key,observation_id,month,created_at) "
            "VALUES ('reply',?,?,?,?,?,?)",
            (other, other, money.source_key, money.observation_id, month_at(now), now),
        )
    assert not authorize_reserved(reserved_reply)
    require_no_execution(reserved_reply)
    with database.snapshot() as connection:
        assert (
            connection.execute(
                "SELECT count(*) FROM shared_billing_admissions WHERE authorized_at IS NULL "
                "AND reconciled_by IS NULL"
            ).fetchone()[0]
            == 2
        )
