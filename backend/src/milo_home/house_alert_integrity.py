"""Check machine ownership, immutable observations and sealed receipt associations."""

import json

from .house_alert_models import AlertPolicy, HouseAlertResult
from .house_alert_queue import run_events
from .house_observations import Observation


def constraints_ok(connection):
    for row in connection.execute(
        "SELECT r.*,c.thread_id,t.owner_id AS actual_owner FROM house_alert_revisions r "
        "JOIN conversations c ON c.id=r.conversation_id JOIN threads t ON t.id=c.thread_id"
    ):
        try:
            policy = AlertPolicy.model_validate_json(row["body"])
            if (str(policy.owner_id), str(policy.conversation_id)) != (
                row["owner_id"],
                row["conversation_id"],
            ):
                return False
            if row["actual_owner"] != row["owner_id"]:
                return False
        except (ValueError, TypeError):
            return False
    for row in connection.execute("SELECT * FROM house_alert_events"):
        try:
            observation = Observation.model_validate_json(row["observation"])
            keys = ("source_id", "target_id", "condition", "state", "observed_at")
            if any(getattr(observation, key) != row[key] for key in keys):
                return False
        except (ValueError, TypeError):
            return False
    for row in connection.execute(
        "SELECT h.*,r.status,r.ended_at,x.result FROM house_alert_receipts h "
        "JOIN runs r ON r.id=h.run_id JOIN reply_execution_results x ON x.run_id=r.id"
    ):
        try:
            result = HouseAlertResult.model_validate_json(row["body"])
            result.require_scope([event["id"] for event in run_events(connection, row["run_id"])])
            if (
                row["body"] != row["result"]
                or row["status"] != "succeeded"
                or row["ended_at"] != row["completed_at"]
            ):
                return False
        except (ValueError, TypeError):
            return False
    return True


def retention_facts(connection, run_id):
    events = run_events(connection, run_id)
    if not events:
        return None
    receipt = connection.execute(
        "SELECT * FROM house_alert_receipts WHERE run_id=?",
        (run_id,),
    ).fetchone()
    facts = {
        "events": [dict(row) for row in events],
        "receipt": dict(receipt) if receipt else None,
    }
    if connection.execute("PRAGMA user_version").fetchone()[0] >= 45:
        facts["operations"] = [
            dict(row)
            for row in connection.execute(
                "SELECT * FROM house_operation_records WHERE run_id=? ORDER BY sequence", (run_id,)
            )
        ]
    return facts


def require_retention(facts, run, result=None):
    from .house_operations_integrity import records_ok

    if not records_ok(facts.get("operations", [])):
        raise ValueError("Machine operation audit differs from its original action")
    events = facts["events"]
    if not events or any(
        event["run_id"] != run["id"]
        or event["conversation_id"] != run["conversation_id"]
        or event["delivery_state"] != "completed"
        for event in events
    ):
        raise ValueError("Machine alert publication is incomplete")
    receipt = facts["receipt"]
    if receipt is None or receipt["completed_at"] != run["ended_at"]:
        raise ValueError("Machine alert receipt is missing")
    saved = HouseAlertResult.model_validate_json(receipt["body"])
    saved.require_scope([event["id"] for event in events])
    if result is not None and result != saved:
        raise ValueError("Machine alert receipt differs from its sealed result")


def expected_observations(facts):
    return [
        {
            "event_id": row["id"],
            "incident_id": row["incident_id"],
            "first_seen_at": row["first_seen_at"],
            "observation": json.loads(row["run_observation"]),
        }
        for row in facts["events"]
    ]
