"""Shared SQL projections and scope checks for independent activity records."""

import json

from .autonomous_models import AutonomousActivityView, AutonomousAttemptView, AutonomousPolicyView
from .errors import ApiError

ACTIVE_ATTEMPTS = "('reserved','running','stopping','needs_reconciliation')"


def observation(now):
    return {"observed_at": now, "expires_at": min(now + 30, 2**63 - 1)}


def missing():
    return ApiError(404, "activity_not_found", "没有找到可访问的活动记录。")


def conflict():
    return ApiError(409, "activity_revision_conflict", "活动安排已经变化，请重新读取后再操作。")


def require_access(connection, user_id):
    if (
        connection.execute(
            "SELECT 1 FROM autonomous_access WHERE user_id=? AND enabled=1", (user_id,)
        ).fetchone()
        is None
    ):
        raise ApiError(403, "activity_access_denied", "这个账号还没有活动访问权限。")


def policy_row(connection):
    return connection.execute(
        "SELECT r.* FROM autonomous_policy p JOIN autonomous_policy_revisions r "
        "ON r.revision=p.revision WHERE p.id=1"
    ).fetchone()


def policy_view(row):
    if row is None:
        return None
    return AutonomousPolicyView.model_validate(
        {
            **dict(row),
            "enabled": bool(row["enabled"]),
            "starts_paused": bool(row["starts_paused"]),
            "publication": json.loads(row["publication"]),
        },
        extra="ignore",
    ).model_dump(mode="json")


def activity_row(connection, activity_id):
    row = connection.execute(
        "SELECT * FROM autonomous_activities WHERE id=?", (activity_id,)
    ).fetchone()
    if row is None:
        raise missing()
    return row


def activity_view(row):
    return AutonomousActivityView.model_validate(dict(row), extra="ignore").model_dump(mode="json")


def opportunity_view(row):
    if row is None:
        return None
    return {
        key: row[key]
        for key in (
            "id",
            "revision",
            "policy_revision",
            "source",
            "activity_id",
            "activity_revision",
            "state",
            "due_at",
        )
    }


def next_opportunity(connection, activity_id=None):
    scope = " AND activity_id=?" if activity_id is not None else ""
    return connection.execute(
        "SELECT * FROM autonomous_opportunities WHERE state='scheduled'"
        + scope
        + " ORDER BY due_at,id LIMIT 1",
        (activity_id,) if activity_id is not None else (),
    ).fetchone()


def attempt_row(connection, attempt_id):
    row = connection.execute(
        "SELECT a.*,o.activity_id FROM autonomous_attempts a "
        "JOIN autonomous_opportunities o ON o.id=a.opportunity_id WHERE a.id=?",
        (attempt_id,),
    ).fetchone()
    if row is None:
        raise missing()
    return row


def attempt_view(row, now):
    if row is None:
        return None
    return AutonomousAttemptView.model_validate(
        {**dict(row), **observation(now)}, extra="ignore"
    ).model_dump(mode="json")


def append_policy(connection, content, revision, now):
    connection.execute(
        "INSERT INTO autonomous_policy_revisions "
        "(revision,enabled,starts_paused,purpose,workspace_id,"
        "workspace_revision,publication,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (
            revision,
            int(content["enabled"]),
            int(content["starts_paused"]),
            content["purpose"],
            content["workspace_id"],
            content["workspace_revision"],
            content["publication"],
            now,
        ),
    )
    connection.execute(
        "INSERT INTO autonomous_policy VALUES (1,?) "
        "ON CONFLICT(id) DO UPDATE SET revision=excluded.revision",
        (revision,),
    )


def cancel_scheduled(connection, now, activity_id=None):
    scope = " AND activity_id=?" if activity_id is not None else ""
    connection.execute(
        "UPDATE autonomous_opportunities SET state='cancelled',revision=revision+1,"
        "updated_at=max(updated_at,?) WHERE state='scheduled'" + scope,
        (now, activity_id) if activity_id is not None else (now,),
    )
