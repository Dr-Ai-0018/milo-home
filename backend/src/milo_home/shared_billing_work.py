"""Preserve queued work across a money wait without creating a new task state."""

from .shared_billing_configuration import configuration


def waiting_input(connection, task_id):
    if configuration(connection) is None:
        return None
    return connection.execute(
        "SELECT w.* FROM shared_billing_work_waits w JOIN work_inputs i ON i.id=w.input_id "
        "WHERE w.task_id=? AND i.task_id=w.task_id AND i.delivery='queued'",
        (task_id,),
    ).fetchone()


def record_wait(runtime, intent, input_id, reason):
    with runtime.database.connect(write=True) as connection:
        if (
            connection.execute(
                "SELECT 1 FROM work_inputs WHERE id=? AND task_id=? AND delivery='queued'",
                (input_id, intent.task_id),
            ).fetchone()
            is None
        ):
            raise ValueError("Only an unclaimed work input can wait for billing")
        connection.execute(
            "INSERT INTO shared_billing_work_waits VALUES (?,?,?,?,?) "
            "ON CONFLICT(task_id) DO UPDATE SET window_id=excluded.window_id,"
            "input_id=excluded.input_id,reason=excluded.reason,created_at=excluded.created_at",
            (intent.task_id, intent.window_id, input_id, reason, int(runtime.clock())),
        )
