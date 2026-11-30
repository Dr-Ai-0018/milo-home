"""Billing outages, private reader failures and complete paired recovery boundaries."""

import json
from uuid import uuid4

import pytest
from test_activity_billing import billed as billed
from test_activity_billing import consumed
from test_autonomous_admission import activity_case as activity_case
from test_autonomous_backup import backup_case as backup_case
from test_autonomous_execution import execution as execution
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

from milo_home.activity_billing_reader import read_snapshot
from milo_home.activity_billing_store import BillingStore, configuration
from milo_home.autonomous_consumer import take_next
from milo_home.autonomous_services import AutonomousServices, service_row
from milo_home.database import Database
from milo_home.errors import ApiError
from milo_home.paired_backup import rehearse_generation
from milo_home.scheduler_cli import StopRequest


def test_bill_outage_is_a_normal_consumer_block_and_recovers_without_clearing_fault(
    billed,
    monkeypatch,
):
    execution, billing, state, _ = billed
    peer, worker, _, _ = execution
    runtime = worker.runtime
    AutonomousServices(runtime.database, runtime.clock).configure(
        runtime, "milo-home-activity.timer", enabled=True
    )
    monkeypatch.setattr("milo_home.autonomous_consumer.timer_active", lambda _: True)
    state["unavailable"] = True
    key = peer[0][0][-1]
    report = take_next(runtime, worker.config, key, 60, StopRequest(), billing=billing)
    assert report == {"outcome": "activity_billing_unavailable", "turns": 0}
    assert not peer[2].exists()
    with runtime.database.snapshot() as connection:
        assert service_row(connection)["fault_code"] is None
    assert (
        take_next(runtime, worker.config, key, 60, StopRequest(), billing=billing)["outcome"]
        == "completed"
    )


def test_reader_errors_do_not_expose_upstream_body_or_credentials(billed):
    _, billing, _, _ = billed
    path = billing.policy.reader
    path.write_text("#!/usr/bin/python3\nprint('sensitive-synthetic-upstream-error')\n")
    path.chmod(0o700)
    with pytest.raises(ApiError) as caught:
        read_snapshot(billing.policy)
    assert caught.value.code == "activity_billing_unavailable"
    assert "sensitive-synthetic" not in str(caught.value)


def test_billing_registration_and_month_cannot_be_silently_removed_or_reduced(billed):
    import sqlite3

    execution, billing, state, _ = billed
    _, worker, _, _ = execution
    state.update(consumed(worker, 123))
    billing.prepare(worker.credential)
    for sql in (
        "DELETE FROM autonomous_billing_policy",
        "DELETE FROM autonomous_billing_months",
        "UPDATE autonomous_billing_months SET quota=0",
    ):
        with (
            pytest.raises(sqlite3.IntegrityError),
            worker.runtime.database.connect(write=True) as connection,
        ):
            connection.execute(sql)


@pytest.mark.parametrize("native_reply_case", [str(uuid4())], indirect=True)
def test_nonempty_billing_permit_and_spend_restore_without_execution_authority(
    backup_case,
    request,
):
    from test_autonomous_backup import capture

    case, billing, state, read = request.getfixturevalue("billed")
    assert backup_case[0] is case
    _, worker, _, source = case
    assert worker.run(source, 60)["outcome"] == "completed"
    state.update(consumed(worker, 123))
    billing.prepare(worker.credential)
    with worker.runtime.database.snapshot() as connection:
        before = {
            name: [tuple(row) for row in connection.execute("SELECT * FROM " + name)]
            for name in (
                "autonomous_billing_revisions",
                "autonomous_billing_policy",
                "autonomous_billing_months",
                "autonomous_billing_observations",
                "autonomous_billing_admissions",
            )
        }
    result = capture(backup_case)
    root = backup_case[1]
    restored = rehearse_generation(root / "archive", root / "restored", result["manifest_sha256"])
    assert restored["file_restore_verified"] and not restored["automatic_resume"]
    database = Database(root / "restored/business.sqlite3")
    with database.snapshot() as connection:
        row = dict(configuration(connection))
        for name, rows in before.items():
            assert [tuple(item) for item in connection.execute("SELECT * FROM " + name)] == rows
    with pytest.raises(ApiError, match="activity_billing_unavailable"):
        BillingStore(database).observe(
            row, read(None), int(worker.runtime.clock()), worker.runtime.native_policy.model
        )
    manifest = json.loads((root / "archive/manifest.json").read_bytes())
    assert manifest["baseline"]["business"]["record_counts"]["autonomous_billing_admissions"] == 1
