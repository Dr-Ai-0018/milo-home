"""Shared money limits preserve each token's authoritative history and pending permits."""

from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from shared_billing_support import consumed, run, setup

from milo_home.activity_billing_models import month_at
from milo_home.database import Database
from milo_home.errors import ApiError
from milo_home.runs import RunStore
from milo_home.shared_billing_permits import authorize, reserve
from milo_home.shared_billing_store import SharedBillingStore


@pytest.fixture
def billed(tmp_path):
    database = Database(tmp_path / "home.sqlite3")
    database.initialize()
    now = [1796000000]
    money, policy, state, reader = setup(database, lambda: now[0])
    return database, now, money, policy, state, reader


def test_aggregate_counts_all_tokens_once_and_preserves_earlier_expensive_month(billed):
    database, now, money, policy, state, _ = billed
    state[policy.sources[0].key].update(consumed(now[0], 28000000))
    state[policy.sources[1].key].update(consumed(now[0], 22000000))
    with pytest.raises(ApiError, match="shared_monthly_budget_exhausted"):
        money.prepare("synthetic-one", "gpt-6.2-sol")
    assert SharedBillingStore(database).summary(now[0])["observed_quota"] == 50000000
    first = policy.sources[0].key
    state[first]["months"].append(
        dict(
            month="2026-10",
            quota=100000000,
            log_count=1,
            max_log_id=1,
        )
    )
    state[first]["used_quota"] += 100000000
    with pytest.raises(ApiError, match="shared_monthly_budget_exhausted"):
        money.prepare("synthetic-one", "gpt-6.2-sol")
    # A historical high month must not prevent revising the current policy.
    assert SharedBillingStore(database).configure(policy, 1, now[0])["revision"] == 2


@pytest.mark.parametrize(
    "damage", ["stale", "identity", "missing_logs", "unit", "model", "disabled"]
)
def test_any_unknown_source_closes_every_entry_before_reservation(billed, damage):
    database, now, money, policy, state, _ = billed
    changes = {
        "stale": {"observed_at": now[0] - 11},
        "identity": {"token_id": 202},
        "missing_logs": {"used_quota": 1},
        "unit": {"quota_per_usd": 1},
        "model": consumed(now[0], 1, model="unexpected-model"),
        "disabled": {"enabled": False},
    }
    state[policy.sources[1].key].update(changes[damage])
    with pytest.raises(ApiError, match="shared_billing_unavailable"):
        money.prepare("synthetic-one", "gpt-6.2-sol")
    with database.snapshot() as connection:
        assert (
            connection.execute("SELECT count(*) FROM shared_billing_admissions").fetchone()[0] == 0
        )


def test_other_credential_and_source_rotation_cannot_escape_old_months(billed):
    database, now, money, policy, _, _ = billed
    with pytest.raises(ApiError, match="shared_billing_unavailable"):
        money.prepare("unregistered-synthetic-key", "gpt-6.2-sol")
    source = policy.sources[1].model_copy(update={"source_id": uuid4()})
    changed = policy.model_copy(update={"sources": [policy.sources[0], source]})
    with pytest.raises(ValueError, match="rotation"):
        SharedBillingStore(database).configure(changed, 1, now[0])
    with pytest.raises(ValueError, match="unique"):
        policy.model_validate(policy.model_dump() | {"sources": [policy.sources[0]] * 2})


def test_source_regression_and_copy_never_create_new_allowance(billed, tmp_path):
    database, now, money, policy, state, reader = billed
    state[policy.sources[0].key].update(consumed(now[0], 1234))
    money.prepare("synthetic-one", "gpt-6.2-sol")
    copied = Database(tmp_path / "copied.sqlite3")
    database.backup(copied.path)
    with pytest.raises(ApiError):
        SharedBillingStore(copied).observe(
            money.row, [reader(source) for source in policy.sources], now[0], "gpt-6.2-sol"
        )
    state[policy.sources[0].key].clear()
    with pytest.raises(ApiError):
        money.prepare("synthetic-one", "gpt-6.2-sol")


def test_atomic_pending_permit_blocks_all_new_entry_kinds_and_authorizes_once(billed):
    database, now, money, _, _, _ = billed
    money.prepare("synthetic-one", "gpt-6.2-sol")
    identity = run(database, now[0])
    with database.connect(write=True) as connection:
        reserve(connection, money, "reply", identity, now[0])
    for kind in ("reply", "work", "activity"):
        with pytest.raises(ApiError, match="shared_billing_pending"):
            with database.connect(write=True) as connection:
                reserve(connection, money, kind, str(uuid4()), now[0])
    with database.connect(write=True) as connection:
        assert authorize(connection, "reply", identity, now[0])
        assert not authorize(connection, "reply", identity, now[0])
    now[0] += 11
    with database.connect(write=True) as connection:
        assert not authorize(connection, "reply", str(uuid4()), now[0])


def test_settlement_needs_original_source_logs_known_stop_and_delay(billed):
    database, now, money, policy, state, _ = billed
    money.prepare("synthetic-one", "gpt-6.2-sol")
    identity = run(database, now[0])
    with database.connect(write=True) as connection:
        reserve(connection, money, "reply", identity, now[0])
        assert authorize(connection, "reply", identity, now[0])
    state[policy.sources[1].key].update(consumed(now[0], 12))
    with database.connect(write=True) as connection:
        connection.execute("UPDATE runs SET status='succeeded',ended_at=?", (now[0],))
    now[0] += 30
    with pytest.raises(ApiError, match="shared_billing_pending"):
        money.prepare("synthetic-one", "gpt-6.2-sol")
    state[policy.sources[0].key].update(consumed(now[0], 25))
    money.prepare("synthetic-two", "gpt-6.2-sol")
    assert SharedBillingStore(database).summary(now[0])["pending_admissions"] == 0


def test_unlaunched_closed_reservation_releases_without_inventing_gateway_cost(billed):
    database, now, money, _, _, _ = billed
    money.prepare("synthetic-one", "gpt-6.2-sol")
    identity = run(database, now[0])
    with database.connect(write=True) as connection:
        reserve(connection, money, "reply", identity, now[0])
        connection.execute("UPDATE runs SET status='failed',ended_at=?", (now[0],))
    money.prepare("synthetic-one", "gpt-6.2-sol")
    assert SharedBillingStore(database).summary(now[0])["pending_admissions"] == 0


def test_startup_spending_is_not_settlement_for_the_later_authorized_turn(billed):
    database, now, money, policy, state, _ = billed
    money.prepare("synthetic-one", "gpt-6.2-sol")
    original_observation = money.observation_id
    identity = run(database, now[0])
    with database.connect(write=True) as connection:
        reserve(connection, money, "reply", identity, now[0])
    now[0] += 11
    source = policy.sources[0].key
    state[source].update(consumed(now[0], 12))
    money.refresh_admission("reply", identity)
    with database.connect(write=True) as connection:
        assert authorize(connection, "reply", identity, now[0])
        assert (
            connection.execute("SELECT observation_id FROM shared_billing_admissions").fetchone()[0]
            == original_observation
        )
        connection.execute("UPDATE runs SET status='succeeded',ended_at=?", (now[0],))
    now[0] += 30
    with pytest.raises(ApiError, match="shared_billing_pending"):
        money.prepare("synthetic-one", "gpt-6.2-sol")
    state[source].update(consumed(now[0], 25, count=2))
    money.prepare("synthetic-one", "gpt-6.2-sol")
    assert SharedBillingStore(database).summary(now[0])["pending_admissions"] == 0


@pytest.mark.parametrize("damage", ["at_limit", "disabled", "identity", "revision"])
def test_presend_refresh_refuses_changed_authority(billed, damage):
    database, now, money, policy, state, _ = billed
    money.prepare("synthetic-one", "gpt-6.2-sol")
    identity = run(database, now[0])
    with database.connect(write=True) as connection:
        reserve(connection, money, "reply", identity, now[0])
    now[0] += 11
    if damage == "revision":
        money.row = money.row | {"revision": money.row["revision"] + 1}
    else:
        state[policy.sources[1].key].update(
            {
                "at_limit": consumed(now[0], policy.monthly_limit_quota),
                "disabled": {"enabled": False},
                "identity": {"token_id": 999},
            }[damage]
        )
    with pytest.raises(ApiError):
        money.refresh_admission("reply", identity)
    with database.snapshot() as connection:
        assert (
            connection.execute("SELECT authorized_at FROM shared_billing_admissions").fetchone()[0]
            is None
        )


def test_expired_money_authorization_does_not_leave_a_legacy_launch(billed):
    database, now, money, _, _, _ = billed
    money.prepare("synthetic-one", "gpt-6.2-sol")
    identity = run(database, now[0])
    with database.connect(write=True) as connection:
        reserve(connection, money, "reply", identity, now[0])
    now[0] += 11
    with database.connect(write=True) as connection:
        assert not RunStore(database).authorize_in_transaction(connection, identity, now[0])
        assert (
            connection.execute(
                "SELECT authorized_at FROM legacy_launches WHERE run_id=?", (identity,)
            ).fetchone()
            is None
        )
        assert (
            connection.execute(
                "SELECT authorized_at FROM shared_billing_admissions WHERE execution_id=?",
                (identity,),
            ).fetchone()[0]
            is None
        )


def test_shanghai_new_month_retains_old_totals_and_unknown_old_admission(billed):
    database, now, money, policy, state, _ = billed
    local = datetime.fromtimestamp(now[0], ZoneInfo("Asia/Shanghai"))
    following = (local.replace(day=1, hour=0, minute=0, second=0) + timedelta(days=32)).replace(
        day=1
    )
    boundary = int(following.timestamp())
    state[policy.sources[0].key].update(consumed(now[0], 49999999))
    money.prepare("synthetic-one", "gpt-6.2-sol")
    identity = run(database, now[0])
    with database.connect(write=True) as connection:
        reserve(connection, money, "reply", identity, now[0])
        authorize(connection, "reply", identity, now[0])
    now[0] = boundary
    with pytest.raises(ApiError, match="shared_billing_pending"):
        money.prepare("synthetic-one", "gpt-6.2-sol")
    summary = SharedBillingStore(database).summary(now[0])
    assert summary["month"] == month_at(boundary) and summary["observed_quota"] == 0
    assert summary["pending_admissions"] == 1
