"""Stop and inspect the original family, then save only original validated results."""

import logging
import sqlite3

from .autonomous_choices import AutonomousChoices
from .autonomous_content import AutonomousContent
from .autonomous_execution_store import TERMINAL, AutonomousExecutionStore
from .autonomous_files import seal_files
from .autonomous_protocol import protocol_proof, seal_result
from .codex_rpc import ProtocolError
from .execution_lock import execution_lock
from .run_transport import unit_empty
from .work_stop import recorded_identity, stop_family

LOGGER = logging.getLogger(__name__)


def save_outputs(runtime, attempt_id, file_store, public_store, lease):
    try:
        seal_files(runtime, attempt_id, file_store, lease=lease)
    except (OSError, ValueError, sqlite3.Error):
        LOGGER.warning("Original activity files still need reconciliation")
    AutonomousChoices(runtime.database, runtime.clock).apply(attempt_id)
    AutonomousContent(
        runtime.database, runtime.clock, private_store=file_store, public_store=public_store
    ).apply(attempt_id)


def recover_activity(runtime, attempt_id, *, file_store=None, public_store=None):
    store = AutonomousExecutionStore(runtime.database, runtime.clock)
    with execution_lock(runtime.database) as lease:
        original_database = runtime._identity(lease)
        row = store.get(attempt_id)
        if row["state"] in TERMINAL:
            if row["state"] == "completed":
                save_outputs(runtime, attempt_id, file_store, public_store, lease)
            return {
                "attempt_id": attempt_id,
                "outcome": row["state"],
                "turns": int(row["authorized_at"] is not None),
            }
        try:
            snapshot = runtime.journal.stream_snapshot(row["stream_id"])
            linked = runtime.journal.business_binding()
            if (
                linked is None
                or linked.binding_id != row["binding_id"]
                or (linked.database, linked.database_device, linked.database_inode)
                != original_database
                or runtime.journal.fingerprint() != row["fingerprint"]
                or snapshot["stream"]["unit"] != row["unit_name"]
            ):
                raise ProtocolError("Activity recovery belongs to another original main")
            entries = snapshot["entries"]
            launched = any(
                e.get("kind") == "process" and e.get("phase") == "launch_intent" for _, e in entries
            )
            if launched:
                identity = recorded_identity(entries, row["unit_name"])
                if not stop_family(identity):
                    raise ProtocolError("Original activity family stop is not confirmed")
                runtime._identity(lease)
                proof = runtime.journal.record(
                    row["stream_id"],
                    {
                        "kind": "work_stop",
                        **identity,
                        "checked_at": int(runtime.clock()),
                    },
                )
            else:
                if snapshot["requests"] or not unit_empty(row["unit_name"]):
                    raise ProtocolError("Activity launch evidence is incomplete")
                proof = None
            if store.get(attempt_id)["stop_confirmed_at"] is None:
                store.fact(attempt_id, stop_confirmed_at=int(runtime.clock()))
            environment = runtime.journal.path.parent / (row["stream_id"] + ".env")
            if environment.exists() or environment.is_symlink():
                from .codex_config import private_read

                private_read(environment)
                environment.unlink()
            if any(request["state"] != "acknowledged" for request in snapshot["requests"]):
                raise ProtocolError("Stopping a family does not resolve unknown native delivery")
            if proof is not None:
                runtime.journal.reconcile_stream(row["stream_id"], proof)
            elif not runtime.journal.close_stream(row["stream_id"], stop=lambda: True):
                raise ProtocolError("Activity stream cannot be reconciled")
            current = store.get(attempt_id)
            if current["request_id"] is None:
                outcome = store.settle(
                    attempt_id,
                    delivery_known=True,
                    outcome="failed",
                    failure_reason="configuration_error",
                )
            else:
                _, terminal, _ = protocol_proof(runtime, current)
                if terminal == "completed":
                    seal_result(runtime, store, attempt_id, lease=lease)
                outcome = store.settle(
                    attempt_id,
                    delivery_known=True,
                    outcome={
                        "completed": "completed",
                        "failed": "failed",
                        "interrupted": "cancelled",
                    }[terminal],
                    failure_reason=None if terminal == "completed" else "interrupted",
                )
            if outcome == "completed":
                save_outputs(runtime, attempt_id, file_store, public_store, lease)
            return {
                "attempt_id": attempt_id,
                "outcome": outcome,
                "turns": int(current["authorized_at"] is not None),
            }
        except (OSError, ValueError, sqlite3.Error, ProtocolError):
            store.mark_unknown(attempt_id)
            return {
                "attempt_id": attempt_id,
                "outcome": "needs_reconciliation",
                "turns": int(row["authorized_at"] is not None),
            }
