"""One stable choice under the host lock; losing an election reserves nothing."""

from .automatic_services import entry_available, require_entry, service_database_matches
from .autonomous_queue import activity_candidate
from .autonomous_services import require_service
from .errors import ApiError
from .execution_health import entry_blocked
from .reception import blocking_reason
from .reply_recovery_queue import candidate as recovery_candidate
from .reply_scope import ReplyScope, queue_counts
from .revisit_queue import candidate_key
from .wakeup_events import EventPlanner
from .work_access import require_access, require_session
from .work_queue import decisions_enabled, next_work


def work_candidate(connection, entry, now):
    try:
        session = require_session(connection, entry["owner_id"], entry["session_id"])
        access = require_access(connection, entry["owner_id"], session["workspace_id"])
    except ApiError:
        return None
    if blocking_reason(connection, entry["owner_id"], "work", now):
        return None
    row = next_work(
        connection,
        entry["owner_id"],
        entry["session_id"],
        access,
        now,
        decisions=decisions_enabled(connection, entry["owner_id"]),
    )
    if row:
        return {"kind": "work", "ready_at": row["ready_at"], "key": row["id"]}
    return None


def automatic_choice(connection, kind, owner, now, boot, *, session=None, reply_candidates=None):
    if not connection.in_transaction:
        raise ValueError("Automatic selection requires an existing transaction")
    entries = {row["kind"]: row for row in connection.execute("SELECT * FROM automatic_services")}
    if kind == "work" and kind not in entries:
        # An upgrade does not silently put the existing work service under new control.
        return {"kind": "work"}
    own = (
        require_service(connection, starting=True)
        if kind == "activity"
        else require_entry(connection, kind, owner)
    )
    if kind == "activity" and own["owner_id"] != owner:
        raise ApiError(409, "service_scope_changed", "活动服务不属于原主对话账号。")
    if kind == "work" and own["session_id"] != session:
        raise ApiError(409, "service_scope_changed", "自动交办主会话与登记不符。")
    if not entry_available(own, now, boot, caller=True):
        return None
    choices = []
    for candidate_kind, entry in entries.items():
        if entry["owner_id"] != owner:
            continue
        if not service_database_matches(connection, entry):
            continue
        if not entry_available(entry, now, boot, caller=candidate_kind == kind):
            continue
        if entry_blocked(connection, owner, candidate_kind, now):
            continue
        if candidate_kind == "work":
            candidate = work_candidate(connection, entry, now)
            if candidate and candidate["ready_at"] <= now:
                choices.append(candidate)
        else:
            scope = ReplyScope(entry["owner_id"])
            if queue_counts(connection, scope.thread_id(connection), now).clock_invalid:
                continue
            if reply_candidates is None:
                planner = EventPlanner(None, scope=scope, include_revisits=True)
                candidates = planner.plan_in_transaction(connection, now)["candidates"]
            else:
                candidates = reply_candidates
            choices.extend(
                {"kind": "reply", "ready_at": row["ready_at"], "key": candidate_key(row)}
                for row in candidates
                if row["ready_at"] <= now
            )
            recovery = recovery_candidate(connection, owner, now)
            if recovery:
                choices.append(recovery)
            from .house_alert_queue import candidate as alert_candidate

            alert = alert_candidate(connection, owner, now)
            if alert:
                choices.append(alert)
    activity = activity_candidate(
        connection, owner, now, boot, caller=kind == "activity", external_ready=bool(choices)
    )
    if activity and not entry_blocked(connection, owner, "activity", now):
        choices.append(activity)
    priority = {"reply": 0, "work": 1, "activity": 2}
    return (
        min(choices, key=lambda row: (row["ready_at"], priority[row["kind"]], row["key"]))
        if choices
        else None
    )
