"""Read actual due activity sources; no idle tick creates an invitation."""

from .automatic_services import entry_available, service_database_matches
from .autonomous_admission import require_authorization
from .autonomous_services import service_row, service_scope
from .errors import ApiError


def activity_candidate(connection, owner, now, boot, *, caller=False, external_ready=False):
    service = service_row(connection)
    if (
        service is None
        or service["owner_id"] != owner
        or not service_database_matches(connection, service)
        or not entry_available(service, now, boot, caller=caller)
    ):
        return None
    rows = connection.execute(
        "SELECT * FROM autonomous_opportunities WHERE state='scheduled' AND due_at<=? "
        "AND created_at<=? AND updated_at<=? "
        "AND (?=0 OR source!='free_choice') ORDER BY due_at,id LIMIT 1000",
        (now, now, now, int(external_ready)),
    ).fetchall()
    for source in rows:
        try:
            policy = require_authorization(connection, source, starting=True)
        except ApiError:
            continue
        if policy["updated_at"] <= now and service_scope(service, policy):
            return {"kind": "activity", "ready_at": source["due_at"], "key": source["id"]}
    return None
