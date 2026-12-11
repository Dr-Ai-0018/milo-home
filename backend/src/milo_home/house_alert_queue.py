"""Machine alerts compete in the original reply queue without fabricated messages."""

import json
import os
from uuid import UUID

from .errors import ApiError
from .execution_budget import reserve_budget
from .house_alert_capabilities import require_wakeup_available, wakeup_available
from .house_alert_models import AlertPolicy, HouseAlertContext, HouseAlertResult
from .house_alert_store import configuration
from .legacy_permits import legacy_schedule_open
from .reception import require_reception, settle_due
from .run_queue import insert_run
from .shared_billing_configuration import configuration as billing_configuration
from .shared_billing_configuration import registration as billing_registration

MAX_WAKE_SECONDS = 300


def candidate(connection, owner, now):
    if not wakeup_available():
        return None
    row = configuration(connection)
    if row is None or row["owner_id"] != owner:
        return None
    policy = AlertPolicy.model_validate_json(row["body"])
    if not policy.enabled or not policy.wake_enabled:
        return None
    billing = billing_configuration(connection)
    if billing is None or not billing_registration(billing).enabled:
        return None
    filename = next(
        item[2] for item in connection.execute("PRAGMA database_list") if item[1] == "main"
    )
    metadata = os.stat(filename)
    if (metadata.st_dev, metadata.st_ino) != (row["database_device"], row["database_inode"]):
        return None
    events = connection.execute(
        "SELECT e.* FROM house_alert_events e JOIN house_alert_states s "
        "ON s.source_id=e.source_id AND s.target_id=e.target_id AND s.condition=e.condition "
        "WHERE e.delivery_state='pending' AND e.state!='normal' "
        "AND e.revision=? AND e.retry_at<=? "
        "AND e.conversation_id=? AND e.received_at<=? AND s.state=e.state "
        "AND s.incident_id=e.incident_id AND json_extract(s.observation,'$.expires_at')>? "
        "ORDER BY e.received_at,e.sequence LIMIT 1",
        (row["revision"], now, row["conversation_id"], now, now),
    ).fetchone()
    if events is None:
        return None
    return {"kind": "reply", "ready_at": events["received_at"], "key": "house:" + events["id"]}


def reserve(connection, scope, selected, timeout, now):
    require_wakeup_available()
    chosen = candidate(connection, scope.owner_id, now)
    if chosen != selected:
        raise ApiError(409, "house_alerts_scope_changed", "待提醒事项已变化。")
    if not legacy_schedule_open(connection, now):
        raise ApiError(409, "work_schedule_closed", "当前只收件，尚未到工作时间。")
    settle_due(connection, now, owner=scope.owner_id)
    require_reception(connection, scope.owner_id, "reply", now)
    timeout = reserve_budget(connection, now, min(timeout, MAX_WAKE_SECONDS), required=True)
    row = configuration(connection)
    event_id = selected["key"].removeprefix("house:")
    run_id = insert_run(
        connection,
        scope.thread_id(connection),
        row["conversation_id"],
        [],
        timeout,
        now,
        scope.owner_id,
    )
    observation = connection.execute(
        "SELECT s.observation FROM house_alert_states s JOIN house_alert_events e "
        "ON s.source_id=e.source_id AND s.target_id=e.target_id AND s.condition=e.condition "
        "WHERE e.id=?",
        (event_id,),
    ).fetchone()[0]
    connection.execute(
        "INSERT INTO house_alert_run_events VALUES (?,?,0,?)", (run_id, event_id, observation)
    )
    connection.execute(
        "UPDATE house_alert_events SET delivery_state='running',run_id=? WHERE id=? "
        "AND delivery_state='pending'",
        (run_id, event_id),
    )
    return run_id


def run_events(connection, run_id):
    if connection.execute("PRAGMA user_version").fetchone()[0] < 43:
        return []
    return connection.execute(
        "SELECT e.*,x.observation AS run_observation,r.machine_id FROM house_alert_events e "
        "JOIN house_alert_run_events x ON x.event_id=e.id "
        "JOIN house_alert_revisions r ON r.revision=e.revision "
        "WHERE x.run_id=? ORDER BY x.ordinal",
        (run_id,),
    ).fetchall()


def saved_context(connection, run_id):
    events = run_events(connection, run_id)
    if not events:
        return None
    row = events[0]
    if any(
        (event["machine_id"], event["revision"]) != (row["machine_id"], row["revision"])
        for event in events
    ):
        raise ValueError("An alert run must have one frozen sender registration")
    return HouseAlertContext(
        machine_id=UUID(row["machine_id"]),
        revision=row["revision"],
        event_ids=tuple(UUID(event["id"]) for event in events),
    )


def launch_allowed(connection, run, now):
    events = run_events(connection, run["id"])
    if not events:
        return True
    if not wakeup_available():
        return False
    current = configuration(connection)
    if current is None:
        return False
    policy = AlertPolicy.model_validate_json(current["body"])
    return bool(
        policy.enabled
        and policy.wake_enabled
        and billing_configuration(connection) is not None
        and billing_registration(billing_configuration(connection)).enabled
        and all(
            event["run_id"] == run["id"]
            and event["delivery_state"] == "running"
            and event["conversation_id"] == run["conversation_id"] == current["conversation_id"]
            and event["revision"] == current["revision"]
            and connection.execute(
                "SELECT 1 FROM house_alert_states WHERE source_id=? AND target_id=? "
                "AND condition=? AND incident_id=? AND state=? "
                "AND json_extract(observation,'$.expires_at')>?",
                (
                    event["source_id"],
                    event["target_id"],
                    event["condition"],
                    event["incident_id"],
                    event["state"],
                    now,
                ),
            ).fetchone()
            and json.loads(event["run_observation"])["observed_at"]
            <= now
            < json.loads(event["run_observation"])["expires_at"]
            for event in events
        )
    )


def reconcile(connection, now):
    if connection.execute("PRAGMA user_version").fetchone()[0] < 43:
        return
    connection.execute(
        "UPDATE house_alert_events AS e SET delivery_state='pending' "
        "WHERE delivery_state='expired' AND run_id IS NULL AND state!='normal' "
        "AND NOT EXISTS (SELECT 1 FROM house_alert_run_events x "
        "JOIN wake_dispatches d ON d.run_id=x.run_id "
        "WHERE x.event_id=e.id AND d.launched_at IS NOT NULL) AND EXISTS "
        "(SELECT 1 FROM house_alert_states s WHERE s.source_id=e.source_id "
        "AND s.target_id=e.target_id AND s.condition=e.condition AND s.state=e.state "
        "AND s.incident_id=e.incident_id AND json_extract(s.observation,'$.expires_at')>?)",
        (now,),
    )
    connection.execute(
        "UPDATE house_alert_events AS e SET delivery_state='expired' "
        "WHERE delivery_state='pending' AND NOT EXISTS (SELECT 1 FROM house_alert_states s "
        "WHERE s.source_id=e.source_id AND s.target_id=e.target_id AND s.condition=e.condition "
        "AND s.state=e.state AND s.incident_id=e.incident_id "
        "AND json_extract(s.observation,'$.expires_at')>?)",
        (now,),
    )
    from .dispatch_results import retry_is_safe

    attempts = connection.execute(
        "SELECT e.id,e.run_id,r.status,r.failure_code,d.launched_at,d.abort_reason,"
        "(SELECT count(*) FROM house_alert_run_events x WHERE x.event_id=e.id) AS attempts "
        "FROM house_alert_events e JOIN runs r ON r.id=e.run_id "
        "JOIN wake_dispatches d ON d.run_id=r.id WHERE e.delivery_state='running' "
        "AND r.status IN ('failed','cancelled','timed_out')"
    ).fetchall()
    for row in attempts:
        safe = retry_is_safe(row) or (
            row["launched_at"] is None
            and row["abort_reason"]
            in {"reception_closed", "reception_clock_invalid", "billing_closed"}
        )
        retry = safe and row["attempts"] < 3
        connection.execute(
            "UPDATE house_alert_events SET delivery_state=?,retry_at=?,run_id=? WHERE id=?",
            (
                "pending" if retry else "blocked",
                now + 30 * row["attempts"] if retry else 0,
                None if retry else row["run_id"],
                row["id"],
            ),
        )


def publish(connection, run, result, now, completed_at):
    if not isinstance(result, HouseAlertResult):
        raise ValueError("Machine receipts require their independent result contract")
    events = run_events(connection, run["id"])
    result.require_scope([event["id"] for event in events])
    previous = connection.execute(
        "SELECT * FROM house_alert_receipts WHERE run_id=?", (run["id"],)
    ).fetchone()
    if previous:
        if previous["body"] != result.model_dump_json() or previous["completed_at"] != completed_at:
            raise ValueError("The saved alert receipt changed")
        return
    if not events or any(event["run_id"] != run["id"] for event in events):
        raise ValueError("The alert delivery scope changed")
    connection.execute(
        "INSERT INTO house_alert_receipts VALUES (?,?,?,?)",
        (run["id"], result.model_dump_json(), completed_at, now),
    )
    connection.execute(
        "UPDATE house_alert_events SET delivery_state='completed' WHERE run_id=?",
        (run["id"],),
    )
    connection.execute(
        "UPDATE runs SET status='succeeded',ended_at=? WHERE id=?",
        (completed_at, run["id"]),
    )
