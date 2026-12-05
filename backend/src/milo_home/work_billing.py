"""Work-specific money preparation and queue outcome after a settlement wait."""

from .shared_billing import SharedBilling


def prepare_billing(runtime, config, credential, *, execute):
    money = SharedBilling(runtime.database, runtime.clock)
    if execute:
        model = runtime.native_policy.model if runtime.native_policy is not None else config.model
        money.prepare(credential, model)
    return money


def settled_outcome(runtime, task_id, outcome):
    with runtime.database.connect() as connection:
        status = connection.execute(
            "SELECT status FROM work_tasks WHERE id=?", (task_id,)
        ).fetchone()[0]
    return outcome if outcome == "billing_wait" and status == "queued" else status
