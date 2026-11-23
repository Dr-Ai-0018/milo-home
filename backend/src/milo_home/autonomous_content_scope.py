"""Authorization and source ownership for explicit activity content actions."""

import json

from .autonomous_admission import AUTHORIZATION, opportunity_row
from .autonomous_storage import activity_row, policy_row
from .errors import ApiError


def source_activity(connection, attempt_id):
    row = connection.execute(
        "SELECT coalesce(p.activity_id,o.activity_id) AS activity_id "
        "FROM autonomous_attempts a JOIN autonomous_opportunities o ON o.id=a.opportunity_id "
        "LEFT JOIN autonomous_applications p ON p.attempt_id=a.id WHERE a.id=?",
        (attempt_id,),
    ).fetchone()
    return row["activity_id"] if row else None


def authorize_content(connection, attempt_id, action):
    row = connection.execute(
        "SELECT a.*,p.state AS application,p.activity_id,p.activity_revision "
        "FROM autonomous_attempts a LEFT JOIN autonomous_applications p ON p.attempt_id=a.id "
        "WHERE a.id=?",
        (attempt_id,),
    ).fetchone()
    if row["state"] != "completed" or row["application"] != "applied":
        raise ApiError(
            409, "activity_content_superseded", "原活动决定尚待核对或已被后来的安排替代。"
        )
    source = opportunity_row(connection, row["opportunity_id"])
    original = connection.execute(
        "SELECT * FROM autonomous_policy_revisions WHERE revision=?", (source["policy_revision"],)
    ).fetchone()
    current = policy_row(connection)
    if (
        current is None
        or not current["enabled"]
        or any(current[key] != original[key] for key in AUTHORIZATION)
    ):
        raise ApiError(409, "activity_content_policy_changed", "活动授权已改变，原内容动作未执行。")
    if row["activity_id"] is not None:
        actual = activity_row(connection, row["activity_id"])
        if actual["revision"] != row["activity_revision"]:
            raise ApiError(409, "activity_content_superseded", "原活动已修订，内容动作未执行。")
    workspace = connection.execute(
        "SELECT enabled,revision FROM workspaces WHERE id=?", (current["workspace_id"],)
    ).fetchone()
    if (
        workspace is None
        or not workspace["enabled"]
        or workspace["revision"] != current["workspace_revision"]
    ):
        raise ApiError(
            409, "activity_workspace_changed", "活动工作区授权已改变，原内容动作未执行。"
        )
    if action.operation == "publish":
        policy = json.loads(current["publication"])
        if (
            policy["mode"] != "publish_authorized"
            or action.kind not in policy["kinds"]
            or "activity_output" not in policy["sources"]
        ):
            raise ApiError(403, "activity_publication_denied", "本轮未获该类活动成果的公开授权。")


def require_owner(connection, attempt_id, action):
    owner = connection.execute(
        "SELECT origin_attempt_id FROM autonomous_content_owners WHERE kind=? AND content_id=?",
        (action.kind, str(action.content_id)),
    ).fetchone()
    if owner is None:
        if action.operation != "draft" or action.expected_version != 0:
            raise ApiError(
                409, "activity_content_not_owned", "该内容不是本次活动可操作的独立副本。"
            )
        table = "public_notes" if action.kind == "note" else "public_works"
        if connection.execute(
            f"SELECT 1 FROM {table} WHERE id=?", (str(action.content_id),)
        ).fetchone():
            raise ApiError(409, "activity_content_not_owned", "这个内容身份已被其他来源使用。")
        connection.execute(
            "INSERT INTO autonomous_content_owners VALUES (?,?,?)",
            (action.kind, str(action.content_id), attempt_id),
        )
        return
    origin = owner["origin_attempt_id"]
    current_activity = source_activity(connection, attempt_id)
    if origin != attempt_id and (
        current_activity is None or source_activity(connection, origin) != current_activity
    ):
        raise ApiError(409, "activity_content_not_owned", "该内容不属于这项活动。")
