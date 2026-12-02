"""Read-only eligibility and independent service evidence, without discovering or claiming."""

from .automatic_services import entry_available, service_database_matches
from .autonomous_admission import require_authorization
from .autonomous_pending import pending_outputs
from .autonomous_services import service_row, service_scope, service_view
from .errors import ApiError
from .execution_budget import shared_budget_view, shared_policy
from .execution_control import execution_busy, working
from .execution_health import entry_blocked


def activity_readiness(connection, policy, source, now, boot):
    service = service_view(connection, now, boot)
    if policy is None or not policy["enabled"]:
        readiness = {"state": "blocked", "reason": "disabled"}
    elif policy["starts_paused"]:
        readiness = {"state": "blocked", "reason": "paused"}
    elif now < policy["updated_at"] or (source and now < source["created_at"]):
        readiness = {"state": "unknown", "reason": None}
    elif pending_outputs(connection, limit=1):
        readiness = {"state": "unknown", "reason": None}
    elif source is None:
        readiness = {"state": "waiting", "reason": "no_opportunity"}
    elif source["due_at"] > now:
        readiness = {"state": "waiting", "reason": "not_due"}
    else:
        readiness = _due(connection, policy, source, now, boot)
    return service, readiness


def _due(connection, policy, source, now, boot):
    try:
        require_authorization(connection, source, starting=True)
    except ApiError:
        return {"state": "unknown", "reason": None}
    entry = service_row(connection)
    if (
        not service_database_matches(connection, entry)
        or not entry_available(entry, now, boot)
        or not service_scope(entry, policy)
        or entry_blocked(connection, entry["owner_id"], "activity", now)
    ):
        return {"state": "blocked", "reason": "service_unavailable"}
    if execution_busy(connection):
        return {"state": "blocked", "reason": "occupancy"}
    if not working(connection, now):
        return {"state": "blocked", "reason": "schedule"}
    budget = shared_policy(connection)
    if budget is None or shared_budget_view(connection, budget, now, 1)["blocking_reason"]:
        return {"state": "blocked", "reason": "budget"}
    return {"state": "ready", "reason": None}
