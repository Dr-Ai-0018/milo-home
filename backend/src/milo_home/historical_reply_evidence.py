"""Narrow evidence gate: no old success is inferred from a legacy answer file."""

import hashlib
import json
import stat

from .codex_rpc import ProtocolError
from .native_reply_route import has_native_route
from .reply_scope import ReplyScope
from .run_transport import unit_empty
from .worker import validate_unit


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def business_evidence(connection, owner, original_id, message_id):
    run = connection.execute(
        "SELECT r.* FROM runs r JOIN reply_run_scopes s ON s.run_id=r.id "
        "WHERE r.id=? AND s.owner_id=?",
        (original_id, owner),
    ).fetchone()
    if run is None or run["status"] != "failed" or run["failure_code"] != "execution_failed":
        raise ProtocolError("Historical compensation requires the original managed failed run")
    ReplyScope(owner).require_thread(connection, run["thread_id"])
    message = connection.execute(
        "SELECT m.*,s.state FROM messages m JOIN message_reply_state s ON s.message_id=m.id "
        "WHERE m.id=?",
        (message_id,),
    ).fetchone()
    if (
        message is None
        or message["author_id"] != owner
        or message["conversation_id"] != run["conversation_id"]
        or message["state"] != "unknown"
        or not message["created_at"] <= run["created_at"] <= run["ended_at"]
    ):
        raise ProtocolError("Historical input is not an unresolved legacy message in this scope")
    runs = [
        row[0]
        for row in connection.execute(
            "SELECT run_id FROM run_messages WHERE message_id=? ORDER BY run_id", (message_id,)
        )
    ]
    ids = [
        row[0]
        for row in connection.execute(
            "SELECT message_id FROM run_messages WHERE run_id=?", (original_id,)
        )
    ]
    if runs != [original_id] or ids != [message_id]:
        raise ProtocolError("Historical input has conflicting or batched execution attempts")
    for query, value in (
        ("SELECT 1 FROM reply_execution_results WHERE run_id=?", original_id),
        ("SELECT 1 FROM message_decision_history WHERE message_id=?", message_id),
        ("SELECT 1 FROM message_reply_links WHERE message_id=?", message_id),
        ("SELECT 1 FROM messages WHERE in_reply_to=? OR run_id=?", None),
    ):
        parameters = (value,) if value is not None else (message_id, original_id)
        if connection.execute(query, parameters).fetchone():
            raise ProtocolError("Historical reply may already be published or sealed")
    dispatch = connection.execute(
        "SELECT run_id,launched_at,settled_at,abort_reason FROM wake_dispatches WHERE run_id=?",
        (original_id,),
    ).fetchone()
    delivery = connection.execute(
        "SELECT e.id,e.message_id,d.* FROM wake_events e JOIN wake_event_delivery d "
        "ON d.event_id=e.id WHERE e.message_id=?",
        (message_id,),
    ).fetchall()
    if (
        not dispatch
        or dispatch["launched_at"] is None
        or dispatch["settled_at"] is None
        or dispatch["abort_reason"] is not None
        or len(delivery) != 1
        or delivery[0]["attempts"] != 1
        or delivery[0]["blocked_reason"] != "execution_failed"
        or delivery[0]["run_id"] is not None
        or not connection.execute(
            "SELECT 1 FROM wake_run_events WHERE run_id=? AND event_id=?",
            (original_id, delivery[0]["id"]),
        ).fetchone()
    ):
        raise ProtocolError("Original launch and settled failure evidence is incomplete")
    return {
        "original_run": dict(run),
        "dispatch": dict(dispatch),
        "delivery": dict(delivery[0]),
        "message_id": message_id,
        "conversation_id": message["conversation_id"],
        "message_sha256": hashlib.sha256(message["body"].encode()).hexdigest(),
        "message_created_at": message["created_at"],
        "message_sequence": message["sequence"],
    }


def evidence(worker, links, original_id, message_id):
    with worker.database.snapshot() as connection:
        value = business_evidence(connection, worker.owner, original_id, message_id)
    run = value["original_run"]
    base = worker._base(original_id)
    if has_native_route(base) or links.inspect(original_id) is not None:
        raise ProtocolError("Native originals require their native recovery path")
    if links.path.exists():
        with links._connect() as native:
            if native.execute(
                "SELECT 1 FROM messages WHERE message_id=?", (message_id,)
            ).fetchone():
                raise ProtocolError("Historical input already has a native delivery")
    if worker.native_runtime.journal.list_streams(unit=validate_unit(run) + ".service"):
        raise ProtocolError("Original execution has native protocol evidence to reconcile")
    if not unit_empty(validate_unit(run)):
        raise ProtocolError("Original execution family stop is unconfirmed")
    answer = base / "rootfs/runtime/answer.json"
    metadata = answer.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 256 * 1024:
        raise ProtocolError("Legacy answer must be a bounded ordinary file")
    content = answer.read_bytes()
    candidate = json.loads(content)
    if (
        len(candidate.get("replies", [])) != 1
        or candidate["replies"][0].get("message_id") != message_id
    ):
        raise ProtocolError("Legacy answer identity is ambiguous")
    body = candidate["replies"][0].get("body")
    if not isinstance(body, str) or not body.strip():
        raise ProtocolError("Legacy answer has no complete candidate body")
    with worker.database.snapshot() as connection:
        if business_evidence(connection, worker.owner, original_id, message_id) != value:
            raise ProtocolError("Historical business evidence changed during inspection")
        if connection.execute(
            "SELECT 1 FROM messages WHERE role='milo' AND body=?", (body,)
        ).fetchone():
            raise ProtocolError("Legacy answer text may already be published")
    value.update(
        {
            "candidate_answer_sha256": hashlib.sha256(content).hexdigest(),
            "candidate_answer_uid": metadata.st_uid,
            "candidate_answer_mode": stat.S_IMODE(metadata.st_mode),
            "candidate_reused": False,
            "decision": "new_native_reply_after_legacy_failure_without_success_protocol",
        }
    )
    return value
