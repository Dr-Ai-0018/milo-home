"""A stopped alert's invalid receipt does not disable ordinary conversations."""

from .house_alert_queue import run_events
from .native_failure import inspect_failure


def isolated_failure(runtime, run):
    if run["status"] != "failed" or run["failure_code"] != "invalid_result":
        return False
    with runtime.database.snapshot() as connection:
        if not run_events(connection, run["id"]):
            return False
    streams = runtime.journal.list_streams(unit=run["unit_name"] + ".service")
    if len(streams) != 1:
        return False
    evidence = inspect_failure(
        runtime.journal.stream_snapshot(streams[0]["stream"]["id"]),
        runtime.conversation_binding().thread_id,
        failure_code="invalid_result",
    )
    return evidence.known and evidence.category == "invalid_result"
