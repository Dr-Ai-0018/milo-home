"""One durable successor permission per original batch; HTTP retries are separate."""

from .native_failure import TRANSIENT


def arm_recovery(worker, run, failure_id, evidence):
    if (
        evidence.category not in TRANSIENT
        or not evidence.known
        or evidence.final_present
        or evidence.terminal != "failed"
    ):
        return
    from .native_messages import NativeMessageStore

    original = NativeMessageStore(worker.native_runtime.journal).inspect(run["id"])
    if (
        original is None
        or original[0].continuation_from
        or original[0].revisit
        or original[0].house_alerts
    ):
        return
    now = int(worker.store.clock())
    automatic = worker.native_runtime.network_policy.automatic_replies and evidence.automatic_safe
    with worker.database.connect(write=True) as connection:
        connection.execute(
            "INSERT INTO reply_recovery_admissions "
            "(original_run_id,owner_id,failure_id,due_at,state,created_at) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT(original_run_id) DO NOTHING",
            (
                run["id"],
                worker.owner,
                failure_id,
                now + 30,
                "waiting" if automatic else "manual",
                now,
            ),
        )


def candidate(connection, owner, now):
    row = connection.execute(
        "SELECT a.* FROM reply_recovery_admissions a JOIN runs r ON r.id=a.original_run_id "
        "WHERE a.owner_id=? AND a.state='waiting' AND a.due_at<=? AND a.created_at<=? "
        "AND r.status='failed' AND NOT EXISTS (SELECT 1 FROM reply_execution_results x "
        "WHERE x.run_id=r.id) AND EXISTS (SELECT 1 FROM run_messages m "
        "JOIN message_reply_state s ON s.message_id=m.message_id "
        "WHERE m.run_id=r.id AND s.state IN ('unprocessed','unknown')) "
        "ORDER BY a.due_at,a.original_run_id LIMIT 1",
        (owner, now, now),
    ).fetchone()
    if row is None:
        return None
    return {"kind": "reply", "ready_at": row["due_at"], "key": "recovery:" + row["original_run_id"]}


def reserve_successor(connection, original_id, successor_id):
    row = connection.execute(
        "SELECT * FROM reply_recovery_admissions WHERE original_run_id=?", (original_id,)
    ).fetchone()
    if row is None:
        return  # A legacy explicit continuation retains its original private gate.
    if row["successor_run_id"] is not None:
        raise ValueError("Original batch already owns its one recovery successor")
    connection.execute(
        "UPDATE reply_recovery_admissions SET successor_run_id=?,state='reserved' "
        "WHERE original_run_id=? AND successor_run_id IS NULL",
        (successor_id, original_id),
    )


def settle_successor(database, run):
    if run["status"] not in {"succeeded", "failed", "cancelled", "timed_out"}:
        return
    with database.connect(write=True) as connection:
        connection.execute(
            "UPDATE reply_recovery_admissions SET state=? WHERE successor_run_id=? "
            "AND state='reserved'",
            ("completed" if run["status"] == "succeeded" else "exhausted", run["id"]),
        )


def settle_closed(database):
    with database.connect(write=True) as connection:
        connection.execute(
            "UPDATE reply_recovery_admissions SET state=CASE WHEN "
            "(SELECT status FROM runs WHERE id=successor_run_id)='succeeded' "
            "THEN 'completed' ELSE 'exhausted' END WHERE state='reserved' AND "
            "successor_run_id IN (SELECT id FROM runs WHERE status IN "
            "('succeeded','failed','cancelled','timed_out'))"
        )


def summary(connection, conversation_id, now):
    row = connection.execute(
        "SELECT coalesce(sum(a.state IN ('waiting','reserved')),0) AS pending,"
        "coalesce(sum(a.state='manual'),0) AS manual,"
        "coalesce(sum(a.state='exhausted'),0) AS exhausted,"
        "min(CASE WHEN a.state='waiting' AND a.due_at>? THEN a.due_at END) AS due_at "
        "FROM reply_recovery_admissions a JOIN run_messages r ON r.run_id=a.original_run_id "
        "JOIN message_reply_state m ON m.message_id=r.message_id "
        "WHERE m.conversation_id=? AND m.state IN ('unprocessed','unknown')",
        (now, conversation_id),
    ).fetchone()
    return {
        "recovery_pending_count": row["pending"],
        "recovery_manual_count": row["manual"],
        "recovery_exhausted_count": row["exhausted"],
        "recovery_after": row["due_at"],
    }
