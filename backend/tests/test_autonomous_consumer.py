"""Finite registered consumer uses real original native worker and synthetic stdio peer."""

from uuid import uuid4

import pytest
from test_autonomous_admission import activity_case as activity_case
from test_autonomous_execution import execution as execution
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

from milo_home.autonomous_consumer import take_next
from milo_home.autonomous_models import AutonomousControlInput, AutonomousOverview
from milo_home.autonomous_queries import AutonomousQueries
from milo_home.autonomous_services import AutonomousServices, service_row
from milo_home.autonomous_sources import AutonomousSources
from milo_home.errors import ApiError
from milo_home.scheduler_cli import StopRequest


@pytest.fixture
def consumer(execution, monkeypatch):
    case, worker, policy, source = execution
    runtime = worker.runtime
    service = AutonomousServices(runtime.database, runtime.clock)
    service.configure(runtime, "milo-home-activity.timer", enabled=True)
    monkeypatch.setattr("milo_home.autonomous_consumer.timer_active", lambda _: True)
    key = case[0][0][-1]
    return execution, service, lambda: take_next(runtime, worker.config, key, 60, StopRequest())


@pytest.mark.parametrize("block", ["future", "cancel", "pause", "schedule", "disabled"])
def test_normal_block_keeps_source_and_has_no_process_or_turn(consumer, block):
    (case, worker, policy, source), service, tick = consumer
    runtime = worker.runtime
    sources = AutonomousSources(runtime.database, runtime.clock)
    if block in {"future", "cancel"}:
        sources.cancel(source, 1)
        if block == "future":
            source = str(uuid4())
            sources.schedule(source, int(runtime.clock()) + 60, 1)
    elif block == "pause":
        owner = case[0][0][1]
        policy.set_access(owner, True)
        policy.control(
            owner, AutonomousControlInput(action="pause", expected_revision=1), str(uuid4())
        )
    elif block == "schedule":
        case[0][0][3].pause(True)
    else:
        service.disable()
    assert tick()["turns"] == 0
    assert not case[2].exists() and not runtime.journal.outstanding()
    with runtime.database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM autonomous_attempts").fetchone()[0] == 0
        if block not in {"cancel"}:
            assert (
                connection.execute(
                    "SELECT state FROM autonomous_opportunities WHERE id=?", (source,)
                ).fetchone()[0]
                == "scheduled"
            )


def test_consumer_runs_once_rest_does_not_repeat_and_real_overview_is_honest(consumer):
    (case, worker, policy, _), _, tick = consumer
    runtime = worker.runtime
    owner = case[0][0][1]
    policy.set_access(owner, True)
    assert tick() == {"outcome": "completed", "turns": 1}
    before = case[2].read_bytes()
    assert tick() == {"outcome": "waiting_or_other_entry_first", "turns": 0}
    assert case[2].read_bytes() == before
    view = AutonomousOverview.model_validate(
        AutonomousQueries(runtime.database, runtime.clock).overview(owner)
    )
    assert view.current_attempt is None and view.next_opportunity is None
    assert view.service.state == "scheduled" and view.readiness.reason == "no_opportunity"
    with runtime.database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM autonomous_applications").fetchone()[0] == 1
        assert (
            connection.execute("SELECT service_revision FROM autonomous_execution").fetchone()[0]
            == 1
        )


def test_failed_result_latches_service_and_next_check_does_not_retry(consumer):
    (case, worker, _, _), _, tick = consumer
    case[3][0] = "invalid"
    assert tick() == {"outcome": "failed", "turns": 1}
    before = case[2].read_bytes()
    assert tick() == {"outcome": "service_disabled_or_faulted", "turns": 0}
    assert case[2].read_bytes() == before
    with worker.runtime.database.snapshot() as connection:
        assert service_row(connection)["fault_code"] == "execution_failed"


def test_real_choice_saves_future_then_same_main_continues_once_and_finishes(consumer):
    import json

    (case, worker, _, _), _, tick = consumer
    runtime = worker.runtime
    case[3][0] = "choose"
    assert tick() == {"outcome": "completed", "turns": 1}
    with runtime.database.snapshot() as connection:
        activity = connection.execute("SELECT * FROM autonomous_activities").fetchone()
        next_ = connection.execute(
            "SELECT * FROM autonomous_opportunities WHERE state='scheduled'"
        ).fetchone()
        assert activity["origin"] == "native_result" and next_["activity_id"] == activity["id"]
    before = case[2].read_bytes()
    assert tick()["turns"] == 0 and case[2].read_bytes() == before
    case[0][1][0] = next_["due_at"]
    case[3][0] = "finish"
    assert tick() == {"outcome": "completed", "turns": 1}
    requests = [json.loads(line) for line in case[2].read_text().splitlines()]
    assert len([r for r in requests if r["method"] == "turn/start"]) == 2
    resumes = [r["params"] for r in requests if r["method"] == "thread/resume"]
    assert len(resumes) == 2 and all(r["threadId"] == "synthetic-main" for r in resumes)
    with runtime.database.snapshot() as connection:
        assert (
            connection.execute("SELECT state FROM autonomous_activities").fetchone()[0]
            == "completed"
        )
        assert (
            connection.execute(
                "SELECT count(*) FROM autonomous_opportunities WHERE state='scheduled'"
            ).fetchone()[0]
            == 0
        )
    assert tick()["turns"] == 0


def test_disable_during_running_only_closes_future_claims(consumer, monkeypatch):
    from milo_home.autonomous_delivery import AutonomousDelivery

    (case, worker, _, _), service, tick = consumer
    record = AutonomousDelivery.record

    def disable_after_accept(self, event):
        record(self, event)
        if event["kind"] == "response" and event["id"] == self.request_id:
            service.disable()

    monkeypatch.setattr(AutonomousDelivery, "record", disable_after_accept)
    assert tick() == {"outcome": "completed", "turns": 1}
    assert tick()["turns"] == 0
    assert not worker.runtime.journal.outstanding()


def test_stop_before_authorization_does_not_invent_started_at(execution):
    from milo_home.execution_lock import execution_lock

    case, worker, policy, source = execution
    owner = case[0][0][1]
    policy.set_access(owner, True)
    with execution_lock(worker.runtime.database) as lease:
        attempt = worker.admission.reserve(source, 60, lease=lease)
        receipt = worker.store.request_stop(owner, attempt["id"], attempt["revision"], str(uuid4()))
        assert receipt["state"] == "requested"
        with pytest.raises(ApiError, match="activity_stop_requested"):
            worker.admission.checkpoint(attempt["id"], lease=lease)
    assert worker.store.get(attempt["id"])["started_at"] is None
    assert not case[2].exists()
