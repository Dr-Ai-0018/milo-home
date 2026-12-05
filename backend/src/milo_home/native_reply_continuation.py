"""Explicitly continue an accepted, stopped reply without replaying its input."""

import secrets
from uuid import UUID

from .auth import digest
from .automatic_services import AutomaticServices, require_entry
from .codex_rpc import ProtocolError
from .dispatch import START_LEASE_SECONDS, DispatchTicket
from .execution_health import record_failure
from .native_continuation_evidence import require_original
from .native_failure import inspect_failure
from .native_messages import NativeMessageStore
from .native_reply_input import native_input_digest, native_reply_input
from .native_reply_recovery import reconcile_native_reply
from .native_reply_route import read_native_route
from .reply_recovery import owned_run
from .reply_recovery_queue import reserve_successor, settle_successor
from .run_queue import queue_run
from .worker import worker_lock


def _reserve(worker, original, links, timeout, lease):
    now = int(worker.store.clock())
    with worker.database.connect(write=True) as connection:
        entry = require_entry(connection, "reply", worker.owner)
        if not entry["enabled"] or entry["fault_code"] not in {
            None,
            "execution_failed",
            "interrupted",
            "needs_reconciliation",
        }:
            raise ProtocolError("Reply service needs separate configuration or publication repair")
        if connection.execute(
            "SELECT 1 FROM reply_execution_results WHERE run_id=?", (str(original.run_id),)
        ).fetchone():
            raise ProtocolError("Sealed original replies require publication recovery")
        run_id = queue_run(
            connection,
            worker.dispatch.scope.thread_id(connection),
            timeout,
            now,
            [str(value) for value in original.message_ids],
            require_policy=True,
        )
        connection.execute("INSERT INTO reply_run_scopes VALUES (?,?)", (run_id, worker.owner))
        reserve_successor(connection, str(original.run_id), run_id)
        token = secrets.token_urlsafe(32)
        deadline = connection.execute(
            "SELECT deadline_at FROM runs WHERE id=?", (run_id,)
        ).fetchone()[0]
        until = min(now + START_LEASE_SECONDS, deadline)
        connection.execute(
            "INSERT INTO wake_dispatches(run_id,token_hash,lease_until) VALUES (?,?,?)",
            (run_id, digest(token), until),
        )
    # A cross-store interruption leaves a reserved run needing reconciliation;
    # it cannot authorize another delivery automatically.
    snapshot = worker.store.snapshot(run_id, include_history=False)
    snapshot["continuation_from"] = str(original.run_id)
    scope = original.model_copy(
        update={
            "run_id": UUID(run_id),
            "continuation_from": original.run_id,
            "input_digest": native_input_digest(native_reply_input(snapshot, worker.owner)),
        }
    )
    links.claim(scope, lease=lease)
    return DispatchTicket(run_id, token, until)


def continue_reply(worker, original_id, timeout):
    with worker_lock(worker.database, worker.runtime) as lease:
        return continue_locked(worker, original_id, timeout, lease)


def continue_locked(worker, original_id, timeout, lease, *, automatic=False):
    worker.native_runtime._identity(lease)
    links = NativeMessageStore(worker.native_runtime.journal)
    existing = links.successor(original_id)
    with worker.database.snapshot() as connection:
        admission = connection.execute(
            "SELECT * FROM reply_recovery_admissions WHERE original_run_id=? AND owner_id=?",
            (original_id, worker.owner),
        ).fetchone()
    successor = (
        str(existing[0].run_id)
        if existing
        else (admission["successor_run_id"] if admission else None)
    )
    if successor:
        run = owned_run(worker.database, worker.owner, successor)
        settle_successor(worker.database, run)
        return {
            "outcome": "continuation_already_recorded",
            "run_id": run["id"],
            "status": run["status"],
        }
    now = int(worker.store.clock())
    if automatic and (
        admission is None
        or admission["state"] != "waiting"
        or admission["due_at"] > now
        or admission["created_at"] > now
        or worker.native_runtime.network_policy is None
        or not worker.native_runtime.network_policy.automatic_replies
    ):
        raise ProtocolError("Automatic continuation requires its original due permission")
    run = owned_run(worker.database, worker.owner, original_id)
    if run["status"] != "failed" or run["failure_code"] not in {"execution_failed", "interrupted"}:
        raise ProtocolError("Only a confirmed failed reply can be continued")
    route = read_native_route(worker._base(original_id), worker.owner, original_id)
    if route is None or route["home"] != str(worker.native_runtime.journal.path.parent):
        raise ProtocolError("Continuation must use the original native home")
    reconcile_native_reply(worker.database, worker._base(original_id), worker.owner, run, lease)
    worker.dispatch.reconcile()
    original = links.inspect(original_id)
    if original is None:
        raise ProtocolError("Original delivery evidence is missing")
    if original[0].house_alerts is not None:
        raise ProtocolError("Machine observations cannot use ordinary message continuation")
    probe = original[0].model_copy(
        update={"run_id": UUID(int=0), "continuation_from": original[0].run_id}
    )
    with links._connect() as connection:
        require_original(links, connection, probe)
    snapshot = worker.native_runtime.journal.stream_snapshot(original[1][0].stream_id)
    evidence = inspect_failure(snapshot, original[0].native_thread_id)
    if automatic and not evidence.automatic_safe:
        raise ProtocolError("Automatic continuation cannot replay tools with uncertain effects")
    blocker = worker._admission_blocker(lease=lease)
    if blocker:
        return {"outcome": blocker}
    if admission is None:
        failure_id = record_failure(
            worker.native_runtime, worker.config, "reply", original_id, evidence
        )
        with worker.database.connect(write=True) as connection:
            connection.execute(
                "INSERT INTO reply_recovery_admissions "
                "(original_run_id,owner_id,failure_id,due_at,state,created_at) "
                "VALUES (?,?,?,?,'manual',?)",
                (original_id, worker.owner, failure_id, now, now),
            )
    ticket = _reserve(worker, original[0], links, timeout, lease)
    try:
        result = worker._execute(ticket.run_id, ticket, lease=lease)
    finally:
        lease.verify()
        worker.dispatch.reconcile()
    worker._settle_service(
        result, AutomaticServices(worker.database, worker.store.clock), lease=lease
    )
    return {"outcome": result["status"], "run_id": result["id"]}
