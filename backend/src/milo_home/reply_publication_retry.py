"""Bounded publication-only recovery of a sealed result under the original lease."""

import sqlite3

from .errors import ApiError
from .native_reply_recovery import reconcile_native_reply
from .reply_receipts import publish_receipt
from .reply_recovery_queue import settle_successor
from .run_transport import unit_empty
from .worker import validate_unit


def retry_sealed(worker, services, lease):
    now = int(worker.store.clock())
    with worker.database.connect(write=True) as connection:
        row = connection.execute(
            "SELECT r.* FROM runs r JOIN reply_run_scopes s ON s.run_id=r.id "
            "JOIN reply_execution_results x ON x.run_id=r.id "
            "WHERE s.owner_id=? AND r.status='running' AND r.stop_reason IS NULL "
            "ORDER BY r.created_at LIMIT 1",
            (worker.owner,),
        ).fetchone()
        if row is None:
            return None
        run = dict(row)
        connection.execute(
            "INSERT INTO reply_publication_retries VALUES (?,0,?) ON CONFLICT(run_id) DO NOTHING",
            (run["id"], now),
        )
        retry = connection.execute(
            "SELECT * FROM reply_publication_retries WHERE run_id=?",
            (run["id"],),
        ).fetchone()
        if retry["attempts"] >= 3:
            return {"outcome": "publication_retries_exhausted"}
        if retry["retry_at"] > now:
            return {"outcome": "publication_wait"}
        connection.execute(
            "UPDATE reply_publication_retries SET attempts=attempts+1,retry_at=? WHERE run_id=?",
            (now + 30 * 2 ** retry["attempts"], run["id"]),
        )
    # Stop and validate the original process evidence. This path creates no RPC.
    reconcile_native_reply(worker.database, worker._base(run["id"]), worker.owner, run, lease)
    if not unit_empty(validate_unit(run)):
        raise ApiError(503, "termination_unknown", "原执行组尚未确认停止，不能补保存。")
    worker._remove_credential(run["id"])
    try:
        published = publish_receipt(
            worker.database, worker.owner, run["id"], clock=worker.store.clock
        )
    except (OSError, ValueError, sqlite3.Error):
        services.fault("reply", worker.owner, "publication_pending")
        return {"outcome": "publication_pending"}
    if not published:
        return {"outcome": "publication_blocked"}
    settle_successor(worker.database, worker.store.get(run["id"]))
    worker._settle_service(worker.store.get(run["id"]), services, lease=lease)
    with worker.database.connect(write=True) as connection:
        connection.execute(
            "UPDATE automatic_services SET fault_code=NULL WHERE kind='reply' AND owner_id=? "
            "AND fault_code='publication_pending'",
            (worker.owner,),
        )
    lease.verify()
    worker.dispatch.reconcile()
    return {"outcome": "publication_recovered"}
