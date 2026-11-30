"""Monthly money admission on the real isolated activity execution path, without a gateway."""

from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from test_autonomous_admission import activity_case as activity_case
from test_autonomous_execution import execution as execution
from test_autonomous_execution import latest, requests
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

from milo_home.activity_billing import ActivityBilling, require_equivalent_profile
from milo_home.activity_billing_models import (
    BillingRegistration,
    BillingSnapshot,
    credential_digest,
    month_at,
)
from milo_home.activity_billing_reader import unavailable
from milo_home.activity_billing_store import BillingStore, configuration
from milo_home.autonomous_delivery import AutonomousDelivery
from milo_home.codex_config import NewawzConfig
from milo_home.database import Database
from milo_home.errors import ApiError


@pytest.fixture
def billed(execution):
    peer, worker, _, _ = execution
    root = peer[0][0][4]
    profile = peer[0][0][-2]
    policy = BillingRegistration(
        version=1,
        source_id=uuid4(),
        token_id=200,
        key_sha256=credential_digest(worker.credential),
        reader=root / "reader",
        activity_profile=profile,
        native_profile=profile,
        quota_per_usd=500000,
        monthly_limit_quota=50000000,
    )
    store = BillingStore(worker.runtime.database)
    store.configure(policy, 0, int(worker.runtime.clock()))
    with worker.runtime.database.snapshot() as connection:
        row = dict(configuration(connection))
    state = {}

    def read(_):
        if state.pop("unavailable", False):
            raise unavailable()
        body = dict(
            version=1,
            source_id=str(policy.source_id),
            observed_at=int(worker.runtime.clock()),
            token_id=200,
            key_sha256=policy.key_sha256,
            enabled=True,
            expires_at=-1,
            unlimited=False,
            available_quota=75000000,
            used_quota=0,
            quota_per_usd=500000,
            months=[],
            models=[],
        )
        body.update(state)
        return BillingSnapshot.model_validate(body)

    billing = ActivityBilling(worker.runtime, row, reader=read)
    worker.billing = billing
    worker.admission.billing = billing
    return execution, billing, state, read


def consumed(worker, quota, *, month=None, log_id=1):
    return {
        "used_quota": quota,
        "months": [
            {
                "month": month or month_at(worker.runtime.clock()),
                "quota": quota,
                "log_count": 1,
                "max_log_id": log_id,
            }
        ],
        "models": [worker.runtime.native_policy.model],
    }


@pytest.mark.parametrize("failure", ["limit", "unavailable", "wrong_token", "stale", "unsettled"])
def test_money_or_unknown_bill_blocks_before_claim_and_never_sends(billed, failure):
    execution, _, state, _ = billed
    peer, worker, _, source = execution
    if failure == "limit":
        state.update(consumed(worker, 50000000))
    elif failure == "unavailable":
        state["unavailable"] = True
    elif failure == "wrong_token":
        state["token_id"] = 201
    elif failure == "stale":
        state["observed_at"] = int(worker.runtime.clock()) - 11
    else:
        state["used_quota"] = 1
    with pytest.raises(ApiError):
        worker.run(source, 60)
    assert not peer[2].exists()
    with worker.runtime.database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM autonomous_attempts").fetchone()[0] == 0
        assert (
            connection.execute("SELECT state FROM autonomous_opportunities").fetchone()[0]
            == "scheduled"
        )


@pytest.mark.parametrize("bypass", ["no_gate", "wrong_key"])
def test_explicit_worker_cannot_bypass_registered_dedicated_identity(billed, bypass):
    execution, _, _, _ = billed
    peer, worker, _, source = execution
    if bypass == "no_gate":
        worker.billing = None
        worker.admission.billing = None
    else:
        worker.credential = "different-synthetic-key"
    with pytest.raises(ApiError, match="activity_billing_unavailable"):
        worker.run(source, 60)
    assert not peer[2].exists()
    with worker.runtime.database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM autonomous_attempts").fetchone()[0] == 0


def test_budget_crossing_during_native_turn_does_not_request_stop(billed, monkeypatch):
    execution, _, state, _ = billed
    _, worker, _, source = execution
    original = AutonomousDelivery.record

    def record(self, event):
        original(self, event)
        if event.get("kind") == "response" and event.get("id") == self.request_id:
            state.update(consumed(worker, 51000000))
            with worker.runtime.database.connect(write=True) as connection:
                connection.execute("UPDATE autonomous_billing_months SET quota=51000000")

    monkeypatch.setattr(AutonomousDelivery, "record", record)
    assert worker.run(source, 60)["outcome"] == "completed"
    row = latest(worker)
    assert row["stop_requested_at"] is None
    assert all(item["method"] != "turn/interrupt" for item in requests(execution))
    with worker.runtime.database.snapshot() as connection:
        permit = connection.execute("SELECT * FROM autonomous_billing_admissions").fetchone()
        assert permit["authorized_at"] is not None and permit["reconciled_by"] is None


def test_settlement_requires_closed_attempt_delay_and_new_gateway_logs(billed):
    execution, billing, state, _ = billed
    peer, worker, _, source = execution
    worker.run(source, 60)
    billing.prepare(worker.credential)
    with worker.runtime.database.snapshot() as connection:
        assert (
            connection.execute(
                "SELECT reconciled_by FROM autonomous_billing_admissions"
            ).fetchone()[0]
            is None
        )
    state.update(consumed(worker, 200))
    billing.prepare(worker.credential)
    with worker.runtime.database.snapshot() as connection:
        assert (
            connection.execute(
                "SELECT reconciled_by FROM autonomous_billing_admissions"
            ).fetchone()[0]
            is None
        )
    peer[0][1][0] += 30
    billing.prepare(worker.credential)
    with worker.runtime.database.snapshot() as connection:
        assert (
            connection.execute(
                "SELECT reconciled_by FROM autonomous_billing_admissions"
            ).fetchone()[0]
            is not None
        )
    assert sum(item["method"] == "turn/start" for item in requests(execution)) == 1


def test_new_shanghai_month_keeps_old_spend_and_starts_its_own_allowance(billed):
    execution, billing, state, read = billed
    _, worker, _, _ = execution
    now = int(worker.runtime.clock())
    local = datetime.fromtimestamp(now, ZoneInfo("Asia/Shanghai"))
    following = (local.replace(day=1, hour=0, minute=0, second=0) + timedelta(days=32)).replace(
        day=1
    )
    boundary = int(following.timestamp())
    old_month = month_at(boundary - 1)
    state.update(consumed(worker, 50000000, month=old_month))
    state["observed_at"] = boundary - 1
    store = BillingStore(worker.runtime.database)
    store.observe(billing.row, read(None), boundary - 1, worker.runtime.native_policy.model)
    state["observed_at"] = boundary
    store.observe(billing.row, read(None), boundary, worker.runtime.native_policy.model)
    summary = store.summary(boundary)
    assert summary["month"] == month_at(boundary) and summary["observed_quota"] == 0
    with worker.runtime.database.snapshot() as connection:
        assert (
            connection.execute(
                "SELECT quota FROM autonomous_billing_months WHERE month=?", (old_month,)
            ).fetchone()[0]
            == 50000000
        )


@pytest.mark.parametrize("damage", ["source_regression", "copied_database"])
def test_restart_cannot_reset_cost_and_restored_copy_has_no_admission_authority(
    billed, tmp_path, damage
):
    execution, billing, state, read = billed
    _, worker, _, _ = execution
    state.update(consumed(worker, 1234))
    billing.prepare(worker.credential)
    if damage == "source_regression":
        state.update(used_quota=0, months=[], models=[])
        store = BillingStore(worker.runtime.database)
    else:
        copy = Database(tmp_path / "copy.sqlite3")
        worker.runtime.database.backup(copy.path)
        store = BillingStore(copy)
    with pytest.raises(ApiError, match="activity_billing_unavailable"):
        store.observe(
            billing.row, read(None), int(worker.runtime.clock()), worker.runtime.native_policy.model
        )


def test_billing_alias_and_env_can_change_without_changing_native_route(execution):
    _, worker, _, _ = execution
    original = worker.config
    data = original.content.decode().replace(original.provider, "activity-provider")
    data = data.replace(original.env_key, "SYNTHETIC_ACTIVITY_KEY")
    data = data.replace(
        'model = "' + original.model + '"',
        'model = "' + worker.runtime.native_policy.model + '"',
        1,
    )
    root = worker.runtime.journal.path.parent
    path = root / "activity-profile.toml"
    path.write_text(data)
    path.chmod(0o600)
    selected = NewawzConfig.load(path)
    require_equivalent_profile(original, selected, worker.runtime.native_policy.model)
    changed = data.replace('wire_api = "responses"', 'wire_api = "chat"')
    path.write_text(changed)
    with pytest.raises(ValueError):
        NewawzConfig.load(path)
    assert worker.runtime.journal.binding_record()["model"] == original.model


def test_real_runtime_loader_preserves_original_binding_with_billing_alias(billed):
    from types import SimpleNamespace

    from milo_home.activity_billing import configured_activity_runtime

    execution, billing, _, _ = billed
    _, worker, _, _ = execution
    original = worker.runtime.journal.binding_record()
    path = worker.runtime.journal.path.parent / "dedicated.toml"
    data = worker.config.content.decode().replace(worker.config.provider, "separate-billing")
    data = data.replace(worker.config.env_key, "ACTIVITY_ONLY_KEY")
    data = data.replace(
        'model = "' + worker.config.model + '"',
        'model = "' + worker.runtime.native_policy.model + '"',
        1,
    )
    path.write_text(data)
    path.chmod(0o600)
    policy = billing.policy.model_copy(update={"activity_profile": path})
    BillingStore(worker.runtime.database).configure(policy, 1, int(worker.runtime.clock()))
    selected, runtime, loaded = configured_activity_runtime(
        worker.runtime.database,
        SimpleNamespace(profile=path, native_home=worker.runtime.journal.path.parent),
    )
    assert selected.content == worker.config.content
    assert runtime.native_policy.digest == worker.runtime.native_policy.digest
    assert runtime.journal.binding_record() == original
    assert loaded.policy.activity_profile == path


def test_service_database_can_read_private_profile_paths_without_accessing_them(billed):
    import json
    import os
    import pwd
    import subprocess
    import sys
    import tempfile
    from pathlib import Path

    execution, billing, _, read = billed
    _, worker, _, _ = execution
    account = pwd.getpwnam("nobody")
    directory = Path(tempfile.mkdtemp(prefix="milo-billing-service-", dir="/tmp"))
    path = directory / "home.sqlite3"
    worker.runtime.database.backup(path)
    os.chown(path, account.pw_uid, account.pw_gid)
    os.chown(directory, account.pw_uid, account.pw_gid)
    # The real root CLI is single-threaded; pytest's peer supervision is not.
    script = """
import json,sys
from pathlib import Path
from milo_home.activity_billing_models import BillingRegistration,BillingSnapshot
from milo_home.activity_billing_store import BillingStore,configuration
from milo_home.database_identity import ServiceDatabase
payload=json.load(sys.stdin)
database=ServiceDatabase(Path(sys.argv[1]),sys.argv[2])
store=BillingStore(database)
store.configure(BillingRegistration.model_validate(payload['policy']),1,payload['now'])
with database.snapshot() as connection:
    row=dict(configuration(connection))
store.observe(row,BillingSnapshot.model_validate(payload['snapshot']),payload['now'],payload['model'])
assert store.summary(payload['now'])['observed_quota']==0
"""
    payload = {
        "policy": billing.policy.model_dump(mode="json"),
        "now": int(worker.runtime.clock()),
        "model": worker.runtime.native_policy.model,
        "snapshot": read(None).model_dump(mode="json"),
    }
    result = subprocess.run(
        [sys.executable, "-c", script, str(path), account.pw_name],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_v40_upgrade_preserves_all_original_rows_and_defaults_to_no_billing(
    private_runtime_directory,
    monkeypatch,
):
    import milo_home.database as module

    database = Database(private_runtime_directory("milo-billing-migration-") / "old.sqlite3")
    with monkeypatch.context() as selected:
        selected.setattr(module, "MIGRATIONS", module.MIGRATIONS[:-1])
        database.initialize()
    with database.connect(write=True) as connection:
        connection.execute("INSERT INTO auth_buckets VALUES ('billing-upgrade-proof',1,1)")
    with database.snapshot() as connection:
        tables = [
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        ]
        before = {
            table: connection.execute('SELECT * FROM "' + table + '"').fetchall()
            for table in tables
        }
    database.initialize()
    with database.snapshot() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 41
        assert configuration(connection) is None
        for table in tables:
            assert connection.execute('SELECT * FROM "' + table + '"').fetchall() == before[table]
