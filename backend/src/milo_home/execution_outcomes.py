"""Project original native outcome evidence into dependency health, without relaunching."""

from .execution_health import record_failure, record_success
from .native_failure import inspect_failure


def observe_outcome(runtime, config, kind, source_id, stream_id, *, succeeded, failure_code=None):
    if runtime.network_policy is None:
        return None
    if succeeded:
        record_success(runtime, config)
        return None
    snapshot = runtime.journal.stream_snapshot(stream_id)
    if (
        kind == "reply"
        and failure_code == "cancelled"
        and cancelled_before_send(runtime, source_id, snapshot)
    ):
        return None
    evidence = inspect_failure(
        snapshot, runtime.conversation_binding().thread_id, failure_code=failure_code
    )
    failure_id = record_failure(runtime, config, kind, source_id, evidence)
    return failure_id, evidence


def cancelled_before_send(runtime, run_id, snapshot):
    with runtime.database.snapshot() as connection:
        dispatch = connection.execute(
            "SELECT launched_at,abort_reason FROM wake_dispatches WHERE run_id=?", (run_id,)
        ).fetchone()
    entries = [entry for _, entry in snapshot["entries"]]
    return bool(
        dispatch
        and dispatch["launched_at"] is None
        and dispatch["abort_reason"]
        in {
            "billing_closed",
            "reception_closed",
            "budget_closed",
            "scope_changed",
            "schedule_closed",
            "revisit_changed",
            "reception_clock_invalid",
        }
        and snapshot["stream"]["state"] == "closed"
        and all(row["state"] == "acknowledged" for row in snapshot["requests"])
        and any(
            item.get("kind") == "process" and item.get("phase") == "stop_confirmed"
            for item in entries
        )
        and not any(
            item.get("kind") == "intent" and item.get("request", {}).get("method") == "turn/start"
            for item in entries
        )
    )
