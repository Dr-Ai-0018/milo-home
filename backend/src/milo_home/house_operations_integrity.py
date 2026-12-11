"""Validate preserved operation records independently of live execution authority."""

from .house_operations_models import OperationRecord


def records_ok(records):
    previous = {}
    for row in records:
        try:
            record = OperationRecord.model_validate_json(row["body"])
            if (
                str(record.action_id) != row["action_id"]
                or str(record.event_id) != row["event_id"]
                or record.phase != row["phase"]
            ):
                return False
            if record.phase == "after":
                old, before = previous.get(str(record.action_id), (None, None))
                if (
                    old is None
                    or before.phase != "before"
                    or old["run_id"] != row["run_id"]
                    or old["event_id"] != row["event_id"]
                    or old["incident_id"] != row["incident_id"]
                    or old["recorded_at"] > row["recorded_at"]
                    or before.target != record.target
                    or before.action != record.action
                ):
                    return False
            elif str(record.action_id) in previous:
                return False
            previous[str(record.action_id)] = (row, record)
        except (ValueError, TypeError, KeyError):
            return False
    return True


def constraints_ok(connection):
    records = connection.execute(
        "SELECT * FROM house_operation_records ORDER BY sequence"
    ).fetchall()
    if not records_ok(records):
        return False
    for row in records:
        if not connection.execute(
            "SELECT 1 FROM house_alert_run_events x JOIN house_alert_events e ON e.id=x.event_id "
            "JOIN runs r ON r.id=x.run_id JOIN reply_run_scopes s ON s.run_id=r.id "
            "JOIN threads t ON t.id=r.thread_id WHERE x.run_id=? AND x.event_id=? "
            "AND e.incident_id=? AND e.conversation_id=r.conversation_id AND s.owner_id=t.owner_id",
            (row["run_id"], row["event_id"], row["incident_id"]),
        ).fetchone():
            return False
    return (
        connection.execute(
            "SELECT 1 FROM house_operation_records b JOIN runs r ON r.id=b.run_id "
            "WHERE r.status='succeeded' AND b.phase='before' "
            "AND NOT EXISTS (SELECT 1 FROM house_operation_records a "
            "WHERE a.action_id=b.action_id AND a.phase='after') LIMIT 1"
        ).fetchone()
        is None
    )
