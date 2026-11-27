"""Explicit one-time new execution; a committed permit is never executed twice."""

import secrets
from uuid import UUID

from .auth import digest
from .automatic_services import AutomaticServices, require_entry
from .codex_rpc import ProtocolError
from .dispatch import START_LEASE_SECONDS, DispatchTicket
from .historical_reply_evidence import business_evidence, evidence, fingerprint
from .historical_reply_permits import read_permit, save_permit
from .native_messages import NativeMessageStore
from .run_queue import queue_run
from .worker import worker_lock


def existing_permit(worker, links, original_id, message_id, permit_id, evidence_digest):
    prior = read_permit(links, permit_id=permit_id)
    if prior is None:
        return None
    if (
        prior["owner_id"] != worker.owner
        or prior["original_run_id"] != original_id
        or prior["message_id"] != message_id
        or prior["evidence_digest"] != evidence_digest
    ):
        raise ProtocolError("Historical permit key was reused with different evidence")
    with worker.database.snapshot() as connection:
        row = connection.execute(
            "SELECT status FROM runs WHERE id=?", (prior["run_id"],)
        ).fetchone()
    return {
        "outcome": "historical_reply_already_recorded",
        "run_id": prior["run_id"],
        "status": row[0] if row else "reservation_not_committed",
        "execution_available": False,
    }


def compensate(worker, original_id, message_id, timeout, *, permit_id=None, evidence_digest=None):
    with worker_lock(worker.database, worker.runtime) as lease:
        runtime = worker.native_runtime
        runtime._identity(lease)
        linked = runtime.journal.business_binding()
        runtime.check_session_binding(worker.owner, linked.session_id, lease=lease)
        runtime.verify_execution_rules()
        links = NativeMessageStore(runtime.journal)
        if permit_id is not None:
            prior = existing_permit(
                worker, links, original_id, message_id, permit_id, evidence_digest
            )
            if prior is not None:
                return prior
        proof = evidence(worker, links, original_id, message_id)
        expected = fingerprint(proof)
        if permit_id is None:
            return {
                "outcome": "historical_reply_inspected",
                "evidence_digest": expected,
                "evidence": proof,
                "execution_available": False,
            }
        if evidence_digest != expected:
            raise ProtocolError("Historical evidence changed after inspection")
        if runtime.journal.outstanding():
            raise ProtocolError("Native execution still needs reconciliation")
        if worker.store.stop_requested and worker.store.stop_requested():
            return {"outcome": "stop_requested"}
        blocker = worker._admission_blocker(lease=lease)
        if blocker:
            return {"outcome": blocker}
        # Root-private ledger access stays outside ServiceDatabase's account switch.
        binding = runtime.journal.binding()
        baseline = runtime.journal.fingerprint()
        with worker.database.connect(write=True) as connection:
            entry = require_entry(connection, "reply", worker.owner)
            if not entry["enabled"] or entry["fault_code"]:
                raise ProtocolError(
                    "Historical compensation requires an enabled healthy reply entry"
                )
            current = business_evidence(connection, worker.owner, original_id, message_id)
            if any(proof[key] != value for key, value in current.items()):
                raise ProtocolError("Historical business evidence changed before reservation")
            now = int(worker.store.clock())
            run_id = queue_run(
                connection,
                worker.dispatch.scope.thread_id(connection),
                timeout,
                now,
                [message_id],
                require_policy=True,
            )
            connection.execute("INSERT INTO reply_run_scopes VALUES (?,?)", (run_id, worker.owner))
            token = secrets.token_urlsafe(32)
            deadline = connection.execute(
                "SELECT deadline_at FROM runs WHERE id=?", (run_id,)
            ).fetchone()[0]
            until = min(now + START_LEASE_SECONDS, deadline)
            connection.execute(
                "INSERT INTO wake_dispatches(run_id,token_hash,lease_until) VALUES (?,?,?)",
                (run_id, digest(token), until),
            )
        permit = {
            "permit_id": str(UUID(permit_id)),
            "run_id": run_id,
            "message_id": message_id,
            "original_run_id": original_id,
            "owner_id": worker.owner,
            "conversation_id": proof["conversation_id"],
            "evidence_digest": expected,
            "evidence": proof,
            "authorized_at": now,
            "native_thread_id": binding.thread_id,
            "baseline_fingerprint": baseline,
            "policy_digest": runtime.native_policy.digest,
        }
        # A crash in this gap leaves an unlaunched reserved run. Its run_messages
        # row rejects another compensation even if no private permit was committed.
        # Recovery can settle it, never relaunch it. The permit precedes all RPCs.
        save_permit(links, permit, lease=lease)
        ticket = DispatchTicket(run_id, token, until)
        try:
            run = worker._execute(run_id, ticket, lease=lease)
        finally:
            lease.verify()
            worker.dispatch.reconcile()
        if run["status"] not in {"succeeded", "cancelled"}:
            AutomaticServices(worker.database, worker.store.clock).fault(
                "reply",
                worker.owner,
                run["failure_code"]
                if run["failure_code"]
                in {"execution_failed", "configuration_error", "invalid_result"}
                else "interrupted",
            )
        return {"outcome": run["status"], "run_id": run_id, "permit_id": permit_id}
