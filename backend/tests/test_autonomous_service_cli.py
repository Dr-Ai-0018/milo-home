"""Actual service registration and finite CLI consumer with a synthetic native peer."""

import json
import sys

from test_autonomous_admission import activity_case as activity_case
from test_autonomous_execution import execution as execution
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

from milo_home.autonomous_services import AutonomousServices
from milo_home.cli import main
from milo_home.work_runtime import configured_native_runtime


def test_register_default_closed_explicit_resume_tick_and_disable(execution, monkeypatch, capsys):
    case, worker, _, _ = execution
    runtime = worker.runtime
    monkeypatch.setenv("MILO_DATABASE", str(runtime.database.path))
    monkeypatch.setattr("milo_home.autonomous_consumer.timer_active", lambda _: True)
    monkeypatch.setattr(
        "milo_home.autonomous_services.AutonomousServices",
        lambda database: AutonomousServices(database, runtime.clock),
    )
    monkeypatch.setattr(
        "milo_home.autonomous_execution_cli.configured_native_runtime",
        lambda database, home, config: configured_native_runtime(
            database, home, config, clock=runtime.clock
        ),
    )
    home = str(runtime.journal.path.parent)

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["milo-home", "activity", *args])
        main()
        return json.loads(capsys.readouterr().out)

    registered = run(
        "service", "register", "--native-home", home, "--timer-unit", "milo-home-activity.timer"
    )
    assert registered["registered"] and not registered["enabled"]
    assert run("service", "resume")["enabled"]
    profile, key = case[0][0][-2:]
    tick = [
        "take-next",
        "--native-home",
        home,
        "--profile",
        str(profile),
        "--credential-file",
        str(key),
        "--timeout",
        "60",
        "--execute",
    ]
    assert run(*tick) == {"outcome": "completed", "turns": 1}
    before = case[2].read_bytes()
    key.rename(key.with_suffix(".not-needed"))
    assert run(*tick) == {"outcome": "waiting_or_other_entry_first", "turns": 0}
    assert case[2].read_bytes() == before  # Empty tick does not even open the missing credential.
    assert not run("service", "disable")["enabled"]
    assert not run("service", "status")["automatic_execution_requested"]
