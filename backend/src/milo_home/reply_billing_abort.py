"""Retire only a proven untouched reservation when the money gate closes."""

from .native_messages import NativeMessageStore
from .native_reply_route import has_native_route
from .shared_billing_configuration import configuration


def retire_unlaunched(worker, run_id, *, lease, reason):
    lease.verify()
    if has_native_route(worker._base(run_id)):
        return False
    native = getattr(worker, "native_runtime", None)
    if native is not None:
        native._identity(lease)
        run = worker.store.get(run_id)
        if native.journal.list_streams(unit=run["unit_name"] + ".service"):
            return False
        if NativeMessageStore(native.journal).inspect(run_id) is not None:
            return False
    lease.verify()
    with worker.database.connect(write=True) as connection:
        row = connection.execute(
            "SELECT r.*,d.launched_at FROM runs r "
            "LEFT JOIN wake_dispatches d ON d.run_id=r.id WHERE r.id=?",
            (run_id,),
        ).fetchone()
        if (
            row is None
            or row["status"] != "queued"
            or row["started_at"] is not None
            or row["launched_at"] is not None
            or connection.execute(
                "SELECT 1 FROM legacy_launches WHERE run_id=? AND authorized_at IS NOT NULL",
                (run_id,),
            ).fetchone()
            or connection.execute(
                "SELECT 1 FROM run_activity WHERE run_id=?",
                (run_id,),
            ).fetchone()
        ):
            return False
        if (
            configuration(connection) is not None
            and connection.execute(
                "SELECT 1 FROM shared_billing_admissions "
                "WHERE kind='reply' AND execution_id=? AND authorized_at IS NOT NULL",
                (run_id,),
            ).fetchone()
        ):
            return False
        now = int(worker.store.clock())
        if now < row["created_at"]:
            return False
        connection.execute(
            "UPDATE runs SET status='cancelled',stop_reason='cancelled',ended_at=?,failure_code=? "
            "WHERE id=? AND status='queued'",
            (now, reason, run_id),
        )
        connection.execute(
            "UPDATE wake_dispatches SET abort_reason='billing_closed' "
            "WHERE run_id=? AND launched_at IS NULL",
            (run_id,),
        )
    lease.verify()
    return True
