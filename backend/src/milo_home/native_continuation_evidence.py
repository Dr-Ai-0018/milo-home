"""Validate immutable stopped delivery evidence before an explicit continuation."""

from .codex_rpc import ProtocolError
from .native_failure import TRANSIENT, inspect_failure


def require_original(store, connection, scope):
    original = store._read(connection, str(scope.continuation_from))
    if original is None:
        raise ProtocolError("Continuation original delivery is missing")
    prior, events = original
    fields = (
        "owner_id",
        "conversation_id",
        "business_binding_id",
        "baseline_fingerprint",
        "policy_digest",
        "native_thread_id",
        "message_ids",
    )
    if (
        prior.continuation_from is not None
        or prior.revisit is not None
        or any(getattr(prior, key) != getattr(scope, key) for key in fields)
        or [event.kind for event in events]
        not in (
            ["sent", "accepted", "stopped"],
            ["sent", "accepted", "terminal", "stopped"],
        )
        or events[-1].stop_confirmed is not True
    ):
        raise ProtocolError("Continuation requires the same accepted and stopped original batch")
    snapshot = store.journal.stream_snapshot(events[0].stream_id)
    if snapshot["stream"]["state"] != "closed" or any(
        row["state"] != "acknowledged" for row in snapshot["requests"]
    ):
        raise ProtocolError("Continuation cannot resolve unknown delivery or stop")
    notifications = [
        entry.get("message", {})
        for _, entry in snapshot["entries"]
        if entry.get("kind") == "notification"
    ]
    final = any(
        message.get("params", {}).get("item", {}).get("phase") == "final_answer"
        for message in notifications
    )
    has_terminal = any(message.get("method") == "turn/completed" for message in notifications)
    if len(events) == 4:
        failure = inspect_failure(snapshot, prior.native_thread_id)
        if (
            events[2].outcome != "failed"
            or failure.terminal != "failed"
            or failure.turn_id != events[1].turn_id
            or failure.category not in TRANSIENT
            or not failure.known
            or failure.final_present
            or final
        ):
            raise ProtocolError("Original terminal does not permit a network-failure continuation")
    elif has_terminal or final:
        raise ProtocolError("Original terminal or final answer must be reconciled first")
    return prior


def claim_continuation(store, connection, scope):
    require_original(store, connection, scope)
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS reply_continuation_once ON deliveries "
        "(json_extract(body,'$.continuation_from')) "
        "WHERE json_extract(body,'$.continuation_from') IS NOT NULL"
    )
    if connection.execute(
        "SELECT 1 FROM deliveries WHERE json_extract(body,'$.continuation_from')=?",
        (str(scope.continuation_from),),
    ).fetchone():
        raise ProtocolError("Original reply already has an explicit continuation")
