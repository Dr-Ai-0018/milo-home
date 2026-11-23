"""Explicit operator policy and independent account grants; no execution side effects."""

import json
import time
from uuid import UUID, uuid4

from .autonomous_inputs import AutonomousPolicyInput
from .autonomous_storage import (
    append_policy,
    cancel_scheduled,
    conflict,
    missing,
    observation,
    policy_row,
    policy_view,
    require_access,
)
from .errors import ApiError


class AutonomousPolicy:
    def __init__(self, database, clock=time.time):
        self.database = database
        self.clock = clock

    def access(self, user_id):
        now = int(self.clock())
        with self.database.snapshot() as connection:
            row = connection.execute(
                "SELECT enabled,updated_at FROM autonomous_access WHERE user_id=?", (user_id,)
            ).fetchone()
            state = "granted" if row is not None and row["enabled"] else "denied"
            if row is not None and row["updated_at"] > now:
                state = "unknown"
            return {**observation(now), "state": state}

    def set_access(self, user_id, enabled):
        user_id = str(UUID(user_id))
        if type(enabled) is not bool:
            raise ValueError("Activity grants require an explicit boolean")
        now = int(self.clock())
        with self.database.connect(write=True) as connection:
            if connection.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone() is None:
                raise missing()
            connection.execute(
                "INSERT INTO autonomous_access VALUES (?,?,1,?) ON CONFLICT(user_id) "
                "DO UPDATE SET enabled=excluded.enabled,revision=revision+"
                "CASE WHEN enabled!=excluded.enabled THEN 1 ELSE 0 END,"
                "updated_at=max(updated_at,excluded.updated_at)",
                (user_id, int(enabled), now),
            )
        return self.access(user_id)

    def show(self):
        with self.database.snapshot() as connection:
            row = policy_row(connection)
            return {
                "policy": policy_view(row),
                "workspace_id": row["workspace_id"] if row else None,
            }

    def configure(self, content: AutonomousPolicyInput, expected_revision, *, first=None):
        now = int(self.clock())
        values = content.model_dump(mode="json")
        values["publication"] = json.dumps(values["publication"], sort_keys=True)
        values["workspace_revision"] = None
        with self.database.connect(write=True) as connection:
            old = policy_row(connection)
            if expected_revision != (old["revision"] if old else 0):
                raise conflict()
            if content.workspace_id is not None:
                workspace = connection.execute(
                    "SELECT revision FROM workspaces WHERE id=? AND enabled=1",
                    (str(content.workspace_id),),
                ).fetchone()
                if workspace is None:
                    raise ApiError(
                        409, "activity_workspace_unavailable", "请先登记可用的主工作区。"
                    )
                values["workspace_revision"] = workspace["revision"]
            enabling = content.enabled and (old is None or not old["enabled"])
            if enabling and first is None:
                raise ApiError(
                    409, "activity_first_opportunity_required", "启用时请明确安排首次自由机会。"
                )
            if first is not None and not enabling:
                raise ValueError("A first opportunity belongs only to explicit enablement")
            if first is not None and first.due_at < now:
                raise ValueError("The first opportunity cannot be backdated")
            revision = expected_revision + 1
            timestamp = max(now, old["updated_at"]) if old else now
            append_policy(connection, values, revision, timestamp)
            # Changed authorization never silently carries forward an old executable source.
            # Claimed sources remain intact for the executor to reconcile its original turn.
            cancel_scheduled(connection, timestamp)
            if first is not None:
                from .autonomous_sources import insert_opportunity

                insert_opportunity(connection, str(first.id), revision, first.due_at, timestamp)
            return policy_view(policy_row(connection))

    def control(self, user_id, body, client_key):
        client_key = str(UUID(client_key))
        now = int(self.clock())
        with self.database.connect(write=True) as connection:
            require_access(connection, user_id)
            previous = connection.execute(
                "SELECT * FROM autonomous_controls WHERE user_id=? AND client_key=?",
                (user_id, client_key),
            ).fetchone()
            if previous is not None:
                if (
                    previous["action"] != body.action
                    or previous["expected_revision"] != body.expected_revision
                ):
                    raise ApiError(
                        409, "activity_idempotency_conflict", "这个操作编号已经用于另一项操作。"
                    )
                return self._control_receipt(previous)
            old = policy_row(connection)
            if old is None or old["revision"] != body.expected_revision:
                raise conflict()
            timestamp = max(now, old["updated_at"])
            values = dict(old)
            values["starts_paused"] = body.action == "pause"
            revision = old["revision"] + 1
            append_policy(connection, values, revision, timestamp)
            operation_id = str(uuid4())
            connection.execute(
                "INSERT INTO autonomous_controls VALUES (?,?,?,?,?,?,?)",
                (
                    operation_id,
                    user_id,
                    client_key,
                    body.action,
                    body.expected_revision,
                    revision,
                    timestamp,
                ),
            )
            row = connection.execute(
                "SELECT * FROM autonomous_controls WHERE operation_id=?", (operation_id,)
            ).fetchone()
            return self._control_receipt(row)

    @staticmethod
    def _control_receipt(row):
        return {
            "operation_id": row["operation_id"],
            "action": row["action"],
            "policy_revision": row["policy_revision"],
            "starts_paused": row["action"] == "pause",
            "applied_at": row["applied_at"],
        }
