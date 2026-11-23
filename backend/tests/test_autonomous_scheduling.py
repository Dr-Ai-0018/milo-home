"""Shared automatic election and independent, fresh activity service evidence."""

from uuid import uuid4

import pytest
from test_autonomous_admission import activity_case as activity_case
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

from milo_home.automatic_queue import automatic_choice
from milo_home.automatic_services import SERVICE_TTL, AutomaticServices
from milo_home.autonomous_inputs import AutonomousActivityInput
from milo_home.autonomous_services import AutonomousServices, service_row, service_view
from milo_home.autonomous_sources import AutonomousSources
from milo_home.database import Database
from milo_home.errors import ApiError
from milo_home.work_tasks import WorkTasks


@pytest.fixture
def scheduled(activity_case):
    case, runtime, policy, source, _ = activity_case
    services = AutonomousServices(runtime.database, runtime.clock)
    services.configure(runtime, "milo-home-activity.timer", enabled=True)
    services.observe(timer_active=True)
    return case, runtime, services, source


def election(case, kind="activity", candidates=None):
    native, runtime, services, _ = case
    owner = native[0][0][1]
    with runtime.database.connect(write=True) as connection:
        return automatic_choice(
            connection,
            kind,
            owner,
            int(runtime.clock()),
            services.boot,
            reply_candidates=candidates,
        )


def test_free_opportunity_yields_to_ready_external_then_runs_when_alone(scheduled):
    case, runtime, _, source = scheduled
    owner = case[0][0][1]
    old = AutomaticServices(runtime.database, runtime.clock)
    old.observe("reply", owner, timer_active=True)
    due = int(runtime.clock())
    replies = [{"ready_at": due, "message_ids": ["synthetic-ready"]}]
    assert election(scheduled, candidates=replies)["kind"] == "reply"
    assert election(scheduled, kind="reply", candidates=replies)["kind"] == "reply"
    assert election(scheduled, candidates=[])["key"] == source
    with runtime.database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM autonomous_attempts").fetchone()[0] == 0


def test_named_activity_earlier_than_later_reply_is_not_starved_and_tie_prefers_reply(scheduled):
    case, runtime, _, free = scheduled
    sources = AutonomousSources(runtime.database, runtime.clock)
    sources.cancel(free, 1)
    identity, source = str(uuid4()), str(uuid4())
    sources.create(
        identity, AutonomousActivityInput(title="实际想法", summary="合成", description="安排")
    )
    due = int(runtime.clock())
    sources.schedule(source, due, 1, activity_id=identity, activity_revision=1)
    owner = case[0][0][1]
    AutomaticServices(runtime.database, runtime.clock).observe("reply", owner, timer_active=True)
    case[0][1][0] += 2
    replies = [{"ready_at": due + 1, "message_ids": ["synthetic-later"]}]
    assert election(scheduled, candidates=replies)["key"] == source
    assert election(scheduled, kind="reply", candidates=replies)["kind"] == "activity"
    replies[0]["ready_at"] = due
    assert election(scheduled, candidates=replies)["kind"] == "reply"


@pytest.mark.parametrize("delay", [0, 1])
def test_work_wins_tie_but_later_work_yields_to_earlier_named_activity(scheduled, delay):
    case, runtime, _, free = scheduled
    sources = AutonomousSources(runtime.database, runtime.clock)
    sources.cancel(free, 1)
    identity, source = str(uuid4()), str(uuid4())
    sources.create(
        identity, AutonomousActivityInput(title="想法", summary="合成", description="安排")
    )
    due = int(runtime.clock())
    sources.schedule(source, due, 1, activity_id=identity, activity_revision=1)
    owner = case[0][0][1]
    session = runtime.journal.business_binding().session_id
    services = AutomaticServices(runtime.database, runtime.clock)
    services.configure("work", owner, "milo-home-work.timer", session=session, enabled=True)
    services.observe("work", owner, timer_active=True)
    tasks = WorkTasks(runtime.database, runtime.clock)
    case[0][1][0] += delay
    tasks.create(owner, session, "合成交办", str(uuid4()))
    assert election(scheduled, candidates=[])["kind"] == ("work" if delay == 0 else "activity")


def test_service_evidence_expires_independently_and_fault_requires_explicit_resume(scheduled):
    _, runtime, services, _ = scheduled
    now = int(runtime.clock())
    with runtime.database.snapshot() as connection:
        assert service_view(connection, now, services.boot)["state"] == "scheduled"
        assert service_view(connection, now + SERVICE_TTL, services.boot)["state"] == "unknown"
        assert service_view(connection, now, "another-boot")["state"] == "unknown"
    services.fault("execution_failed")
    services.observe(timer_active=True)
    with pytest.raises(ApiError, match="activity_service_faulted"):
        services.configure(runtime, "milo-home-activity.timer", enabled=True)
    services.disable()
    with runtime.database.snapshot() as connection:
        assert service_view(connection, now, services.boot)["state"] == "faulted"
    services.resume()
    with runtime.database.snapshot() as connection:
        assert service_row(connection)["fault_code"] is None
        assert service_view(connection, now, services.boot)["state"] == "unknown"


def test_copied_database_does_not_inherit_activity_service_authority(scheduled, tmp_path):
    _, runtime, services, _ = scheduled
    path = tmp_path / "copied.sqlite3"
    runtime.database.backup(path)
    copied = Database(path)
    with copied.snapshot() as connection:
        assert service_view(connection, int(runtime.clock()), services.boot)["state"] == "unknown"
    with pytest.raises(ApiError, match="activity_service_unavailable"):
        AutonomousServices(copied, runtime.clock).observe(timer_active=True)
