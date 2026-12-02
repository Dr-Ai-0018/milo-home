"""Known failures remain local on the actual work and activity consumers."""

from argparse import Namespace
from uuid import uuid4

import pytest
from test_autonomous_admission import activity_case as activity_case
from test_autonomous_consumer import consumer as consumer
from test_autonomous_execution import execution as execution
from test_execution_network import enable
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

from milo_home.autonomous_consumer import take_next as activity_tick
from milo_home.autonomous_sources import AutonomousSources
from milo_home.codex_config import NewawzConfig
from milo_home.scheduler_cli import StopRequest
from milo_home.work_execution import take_next
from milo_home.work_process import WorkLauncher
from milo_home.work_tasks import WorkTasks


def test_work_failure_does_not_lock_later_task_or_replay_failed_input(
    native_reply_case, monkeypatch
):
    runtime = enable(native_reply_case, monkeypatch)
    case = native_reply_case[0]
    owner = case[0][1]
    linked = runtime.journal.business_binding()
    services = case[2]
    services.resume("work", owner)
    services.observe("work", owner, timer_active=True)
    config = NewawzConfig.load(case[0][-2])
    monkeypatch.setattr(
        "milo_home.work_process.network_command", lambda runtime, config, argv: argv
    )
    monkeypatch.setattr("milo_home.work_process.DirectUnit", native_reply_case[4][0])
    launcher = WorkLauncher(runtime, config, runtime.journal.installation())
    tasks = WorkTasks(runtime.database, runtime.clock)
    tasks.create(owner, linked.session_id, "合成失败任务", str(uuid4()))
    native_reply_case[3][0] = "auto-work-network-failed"
    args = Namespace(owner=owner, session=linked.session_id, timeout=60)
    with pytest.raises(SystemExit):
        take_next(launcher, StopRequest(), args, "synthetic-secret", True)
    with runtime.database.snapshot() as connection:
        assert (
            connection.execute(
                "SELECT fault_code FROM automatic_services WHERE kind='work'"
            ).fetchone()[0]
            is None
        )
        assert (
            connection.execute(
                "SELECT category FROM execution_failures WHERE kind='work'"
            ).fetchone()[0]
            == "transient"
        )
    tasks.create(owner, linked.session_id, "合成后续任务", str(uuid4()))
    native_reply_case[3][0] = "auto-work-accepted"
    take_next(launcher, StopRequest(), args, "synthetic-secret", True)
    with runtime.database.snapshot() as connection:
        assert [
            r[0] for r in connection.execute("SELECT status FROM work_tasks ORDER BY sequence")
        ] == ["failed", "completed"]
        assert connection.execute("SELECT count(*) FROM execution_windows").fetchone()[0] == 2


def test_activity_failure_preserves_history_and_later_opportunity_still_runs(consumer, monkeypatch):
    (case, worker, _, _), _, _ = consumer
    runtime = enable(case, monkeypatch)
    case[3][0] = "network-failed"
    key = case[0][0][-1]
    assert activity_tick(runtime, worker.config, key, 60, StopRequest())["outcome"] == "failed"
    with runtime.database.snapshot() as connection:
        assert connection.execute("SELECT fault_code FROM autonomous_service").fetchone()[0] is None
        assert (
            connection.execute(
                "SELECT category FROM execution_failures WHERE kind='activity'"
            ).fetchone()[0]
            == "transient"
        )
    AutonomousSources(runtime.database, runtime.clock).schedule(
        str(uuid4()), int(runtime.clock()), 1
    )
    case[3][0] = "rest"
    assert activity_tick(runtime, worker.config, key, 60, StopRequest())["outcome"] == "completed"
    with runtime.database.snapshot() as connection:
        assert [
            r[0]
            for r in connection.execute("SELECT state FROM autonomous_attempts ORDER BY sequence")
        ] == ["failed", "completed"]
