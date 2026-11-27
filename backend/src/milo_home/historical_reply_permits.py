"""Append-only, single-use authority for a new reply to an isolated legacy input."""

import hashlib
import json
from uuid import UUID

from .codex_rpc import ProtocolError
from .native_message_scope import HistoricalReplyContext


def migrate(connection):
    connection.execute(
        "CREATE TABLE historical_reply_permits ("
        "permit_id TEXT PRIMARY KEY, message_id TEXT NOT NULL UNIQUE, "
        "original_run_id TEXT NOT NULL UNIQUE, run_id TEXT NOT NULL UNIQUE, "
        "body TEXT NOT NULL, digest TEXT NOT NULL)"
    )
    for operation in ("UPDATE", "DELETE"):
        connection.execute(
            f"CREATE TRIGGER immutable_historical_reply_permits_{operation.lower()} "
            f"BEFORE {operation} ON historical_reply_permits "
            "BEGIN SELECT RAISE(ABORT,'Historical reply permit is immutable'); END"
        )


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def read_permit(store, *, permit_id=None, run_id=None):
    if not store.path.exists():
        store.inspect(UUID(int=0))
        return None
    with store._connect() as connection:
        if connection.execute("PRAGMA user_version").fetchone()[0] < 3:
            return None
        return _read(connection, "permit_id" if permit_id else "run_id", permit_id or run_id)


def _read(connection, field, identity):
    row = connection.execute(
        f"SELECT * FROM historical_reply_permits WHERE {field}=?", (str(UUID(str(identity))),)
    ).fetchone()
    if row is None:
        return None
    value = json.loads(row[4])
    if (
        encoded(value) != row[4]
        or hashlib.sha256(row[4].encode()).hexdigest() != row[5]
        or [value[key] for key in ("permit_id", "message_id", "original_run_id", "run_id")]
        != list(row[:4])
        or hashlib.sha256(json.dumps(value["evidence"], sort_keys=True).encode()).hexdigest()
        != value["evidence_digest"]
        or value["evidence"]["message_id"] != value["message_id"]
        or value["evidence"]["original_run"]["id"] != value["original_run_id"]
    ):
        raise ProtocolError("Historical reply permit evidence differs")
    return value


def save_permit(store, value, *, lease):
    store._lease(lease)
    body = encoded(value)
    if len(body.encode()) > 32768:
        raise ProtocolError("Historical reply evidence exceeds its bounded size")
    with store._connect(write=True, create=True) as connection:
        connection.execute(
            "INSERT INTO historical_reply_permits VALUES (?,?,?,?,?,?)",
            (
                value["permit_id"],
                value["message_id"],
                value["original_run_id"],
                value["run_id"],
                body,
                hashlib.sha256(body.encode()).hexdigest(),
            ),
        )
    store._lease(lease)


def context(value):
    return HistoricalReplyContext.model_validate(
        {key: value[key] for key in ("permit_id", "original_run_id", "evidence_digest")}
    )


def require_permit(connection, scope):
    value = _read(connection, "run_id", scope.run_id)
    if (
        value is None
        or context(value) != scope.historical_reply
        or value["owner_id"] != str(scope.owner_id)
        or value["conversation_id"] != str(scope.conversation_id)
        or scope.message_ids != (UUID(value["message_id"]),)
        or value["native_thread_id"] != scope.native_thread_id
        or value["baseline_fingerprint"] != scope.baseline_fingerprint
        or value["policy_digest"] != scope.policy_digest
    ):
        raise ProtocolError("Native historical reply differs from its one-time permit")
