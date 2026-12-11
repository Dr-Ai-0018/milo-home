"""Only proved, controlled cancellations may skip dependency failure projection."""

from types import SimpleNamespace

import pytest

from milo_home.database import Database
from milo_home.execution_outcomes import cancelled_before_send


@pytest.fixture
def cancelled(tmp_path):
    database = Database(tmp_path / "outcomes.sqlite3")
    database.path.touch(mode=0o600)
    with database.connect(write=True) as connection:
        connection.execute(
            "CREATE TABLE wake_dispatches(run_id TEXT, launched_at INTEGER, abort_reason TEXT)"
        )
        connection.execute("INSERT INTO wake_dispatches VALUES ('run',NULL,'billing_closed')")
    snapshot = {
        "stream": {"state": "closed"},
        "requests": [{"state": "acknowledged"}],
        "entries": [(1, {"kind": "process", "phase": "stop_confirmed"})],
    }
    return SimpleNamespace(database=database), snapshot


@pytest.mark.parametrize(
    "reason",
    [
        "billing_closed",
        "reception_closed",
        "budget_closed",
        "scope_changed",
        "schedule_closed",
        "revisit_changed",
        "reception_clock_invalid",
    ],
)
def test_known_closed_unsent_cancellation_does_not_poison_dependency(cancelled, reason):
    runtime, snapshot = cancelled
    with runtime.database.connect(write=True) as connection:
        connection.execute("UPDATE wake_dispatches SET abort_reason=?", (reason,))
    assert cancelled_before_send(runtime, "run", snapshot)


@pytest.mark.parametrize(
    "damage", ["sent", "unknown_reason", "open", "unacked", "unstopped", "intent"]
)
def test_uncertain_or_sent_cancellation_keeps_failure_protection(cancelled, damage):
    runtime, snapshot = cancelled
    with runtime.database.connect(write=True) as connection:
        if damage == "sent":
            connection.execute("UPDATE wake_dispatches SET launched_at=123")
        elif damage == "unknown_reason":
            connection.execute("UPDATE wake_dispatches SET abort_reason='interrupted'")
    if damage == "open":
        snapshot["stream"]["state"] = "open"
    elif damage == "unacked":
        snapshot["requests"][0]["state"] = "unknown"
    elif damage == "unstopped":
        snapshot["entries"] = [(1, {"kind": "process", "phase": "stop_unknown"})]
    elif damage == "intent":
        snapshot["entries"].append((2, {"kind": "intent", "request": {"method": "turn/start"}}))
    assert not cancelled_before_send(runtime, "run", snapshot)
