"""Actual private execution entry points with synthetic peers and authoritative bills."""

from uuid import uuid4

import pytest
from shared_billing_support import consumed, setup
from test_autonomous_admission import activity_case as activity_case
from test_autonomous_execution import execution as execution
from test_autonomous_execution import requests as activity_requests
from test_execution_control import execution_case as execution_case
from test_historical_reply import historical as historical
from test_native_reply_execution import native_reply_case as native_reply_case
from test_native_reply_execution import requests, tick
from test_reply_execution import latest, ready, send
from test_reply_readiness import preparation as preparation
from test_work_cli import runtime_case as runtime_case
from test_work_process import fake_units as fake_units
from test_work_process import launch_case as launch_case
from test_work_tasks import create
from test_work_tasks import work_case as work_case

from milo_home.errors import ApiError
from milo_home.reply_recovery import replay
from milo_home.shared_billing_store import SharedBillingStore
from milo_home.work_delivery import WorkDelivery
from milo_home.work_recovery import WorkRecovery


@pytest.fixture
def shared_reply(native_reply_case, monkeypatch):
    case = native_reply_case[0]
    database = case[0][0]
    money, policy, state, reader = setup(
        database, lambda: case[1][0], credential="synthetic-private-file-key"
    )
    monkeypatch.setattr("milo_home.shared_billing.read_snapshot", reader)
    return native_reply_case, money, policy, state


def test_reply_budget_blocks_before_any_source_claim_and_does_not_fault(shared_reply, client):
    native, _, policy, state = shared_reply
    case = native[0]
    state[policy.sources[1].key].update(consumed(case[1][0], 50000000))
    send(client, case)
    ready(case)
    assert tick(native)["outcome"] == "shared_monthly_budget_exhausted"
    assert not native[2].exists()
    with case[0][0].snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM runs").fetchone()[0] == 0
        assert (
            connection.execute(
                "SELECT fault_code FROM automatic_services WHERE kind='reply'"
            ).fetchone()[0]
            is None
        )


def test_reply_charges_common_gate_and_result_replay_never_reads_billing(
    shared_reply, client, monkeypatch
):
    native, _, policy, state = shared_reply
    case = native[0]
    database, owner, _, _, directory, *_ = case[0]
    send(client, case)
    ready(case)
    assert tick(native)["outcome"] == "succeeded"
    identity = latest(database)["id"]
    with database.snapshot() as connection:
        permit = connection.execute("SELECT * FROM shared_billing_admissions").fetchone()
        assert permit["kind"] == "reply" and permit["execution_id"] == identity
        assert permit["authorized_at"] is not None
    before = requests(native)

    def unavailable(_):
        pytest.fail("Result-only replay must not consult the billing source")

    monkeypatch.setattr("milo_home.shared_billing.read_snapshot", unavailable)
    assert replay(database, directory, owner, identity)["outcome"] == "succeeded"
    assert requests(native) == before
    # A different token's spend counts toward the next reply's shared limit.
    monkeypatch.setattr("milo_home.shared_billing.read_snapshot", shared_reply[1].reader)
    state[policy.sources[0].key].update(consumed(case[1][0], 1))
    state[policy.sources[1].key].update(consumed(case[1][0], 50000000))
    case[1][0] += 30
    send(client, case)
    ready(case)
    assert tick(native)["outcome"] == "shared_monthly_budget_exhausted"
    assert sum(item["method"] == "turn/start" for item in requests(native)) == 1


def test_historical_compensation_cannot_bypass_shared_gate(historical, monkeypatch):
    native, selection, _ = historical
    case = native[0]
    money, policy, state, reader = setup(
        case[0][0], lambda: case[1][0], credential="synthetic-private-file-key"
    )
    state[policy.sources[1].key].update(consumed(case[1][0], 50000000))
    monkeypatch.setattr("milo_home.shared_billing.read_snapshot", reader)
    assert tick(native, historical_reply=selection)["outcome"] == "shared_monthly_budget_exhausted"
    assert not native[2].exists()
    assert SharedBillingStore(case[0][0]).summary(case[1][0])["pending_admissions"] == 0


def test_activity_uses_common_gate_and_unknown_bill_keeps_source_scheduled(execution):
    case, worker, _, source = execution
    money, policy, state, _ = setup(
        worker.runtime.database, worker.runtime.clock, credential=worker.credential
    )
    worker.money = money
    state[policy.sources[1].key]["observed_at"] = int(worker.runtime.clock()) - 11
    with pytest.raises(ApiError, match="shared_billing_unavailable"):
        worker.run(source, 60)
    assert not case[2].exists()
    state[policy.sources[1].key].clear()
    assert worker.run(source, 60)["outcome"] == "completed"
    assert sum(item["method"] == "turn/start" for item in activity_requests(execution)) == 1
    with worker.runtime.database.snapshot() as connection:
        assert (
            connection.execute("SELECT kind FROM shared_billing_admissions").fetchone()[0]
            == "activity"
        )


def test_work_wait_retains_queued_input_then_resumes_without_repeating_first_turn(
    launch_case,
    fake_units,
    monkeypatch,
):
    case, runtime, journal, launcher, output, _ = launch_case
    work = case[0]
    money, policy, state, reader = setup(
        runtime.database, runtime.clock, credential="synthetic-secret", model="synthetic-model"
    )
    monkeypatch.setattr("milo_home.shared_billing.read_snapshot", reader)
    task = create(work)
    extra, _ = work[5].append(work[1], task["id"], "后一轮等待结算", str(uuid4()))
    window, result = launcher.run_task(work[1], task["id"], 60, credential="synthetic-secret")
    assert (result.outcome, result.turns) == ("billing_wait", 1)
    assert not journal.outstanding()
    with runtime.database.snapshot() as connection:
        assert connection.execute("SELECT status FROM work_tasks").fetchone()[0] == "queued"
        assert (
            connection.execute(
                "SELECT delivery FROM work_inputs WHERE id=?", (extra["id"],)
            ).fetchone()[0]
            == "queued"
        )
        assert connection.execute("SELECT count(*) FROM execution_permits").fetchone()[0] == 1
        assert connection.execute("SELECT state FROM execution_windows").fetchone()[0] == "closed"
    assert WorkRecovery(runtime).replay_results(work[1], window) == 1
    state[policy.sources[0].key].update(consumed(runtime.clock(), 10, model="synthetic-model"))
    case[-1][0] += 30
    _, result = launcher.run_task(work[1], task["id"], 60, credential="synthetic-secret")
    assert (result.outcome, result.turns) == ("completed", 1)
    starts = [line for line in output.read_text().splitlines() if '"method": "turn/start"' in line]
    assert len(starts) == 2
    with runtime.database.snapshot() as connection:
        assert (
            connection.execute("SELECT count(*) FROM shared_billing_work_waits").fetchone()[0] == 0
        )
        assert connection.execute("SELECT count(*) FROM work_results").fetchone()[0] == 2


def test_work_initial_unknown_bill_preserves_unclaimed_task_and_zero_processes(
    launch_case, monkeypatch
):
    case, runtime, _, launcher, output, _ = launch_case
    _, policy, state, reader = setup(
        runtime.database, runtime.clock, credential="synthetic-secret", model="synthetic-model"
    )
    monkeypatch.setattr("milo_home.shared_billing.read_snapshot", reader)
    state[policy.sources[1].key]["observed_at"] = int(runtime.clock()) - 11
    task = create(case[0])
    with pytest.raises(ApiError, match="shared_billing_unavailable"):
        launcher.run_task(case[0][1], task["id"], 60, credential="synthetic-secret")
    assert not output.exists()
    with runtime.database.snapshot() as connection:
        assert connection.execute("SELECT status FROM work_tasks").fetchone()[0] == "queued"
        assert connection.execute("SELECT count(*) FROM execution_windows").fetchone()[0] == 0


def test_work_expiry_at_send_returns_unclaimed_input_without_false_delivery(
    launch_case,
    fake_units,
    monkeypatch,
):
    case, runtime, _, launcher, output, _ = launch_case
    _, _, _, reader = setup(
        runtime.database, runtime.clock, credential="synthetic-secret", model="synthetic-model"
    )
    monkeypatch.setattr("milo_home.shared_billing.read_snapshot", reader)
    authorize = WorkDelivery._authorize

    def expire(delivery, input_id):
        case[-1][0] += 11
        return authorize(delivery, input_id)

    monkeypatch.setattr(WorkDelivery, "_authorize", expire)
    task = create(case[0])
    _, result = launcher.run_task(case[0][1], task["id"], 60, credential="synthetic-secret")
    assert (result.outcome, result.turns) == ("billing_wait", 0)
    assert '"method": "turn/start"' not in output.read_text()
    with runtime.database.snapshot() as connection:
        assert connection.execute("SELECT status FROM work_tasks").fetchone()[0] == "queued"
        assert connection.execute("SELECT delivery FROM work_inputs").fetchone()[0] == "queued"
        assert (
            connection.execute("SELECT authorized_at FROM shared_billing_admissions").fetchone()[0]
            is None
        )
