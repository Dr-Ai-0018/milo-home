"""Persist actual intentions and explicitly authorized one-turn opportunities."""

import time
from uuid import UUID

from .autonomous_inputs import AutonomousActivityInput
from .autonomous_storage import (
    activity_row,
    activity_view,
    cancel_scheduled,
    conflict,
    missing,
    opportunity_view,
    policy_row,
)
from .errors import ApiError


def insert_opportunity(connection, identity, policy_revision, due_at, now, activity=None):
    activity_id = activity["id"] if activity else None
    activity_revision = activity["revision"] if activity else None
    source = "activity" if activity else "free_choice"
    previous = connection.execute(
        "SELECT * FROM autonomous_opportunities WHERE id=?", (identity,)
    ).fetchone()
    if previous is not None:
        original = (
            previous["policy_revision"],
            previous["due_at"],
            previous["activity_id"],
            previous["activity_revision"],
        )
        if original != (policy_revision, due_at, activity_id, activity_revision):
            raise conflict()
        # Even cancelled/consumed identities return their original record, never reopen.
        return opportunity_view(previous)
    scope = "activity_id=?" if activity else "source='free_choice'"
    if (
        connection.execute(
            "SELECT 1 FROM autonomous_opportunities WHERE state IN ('scheduled','claimed') AND "
            + scope,
            (activity_id,) if activity else (),
        ).fetchone()
        is not None
    ):
        raise ApiError(409, "activity_opportunity_exists", "已有这件事的活动机会，请先核对原安排。")
    connection.execute(
        "INSERT INTO autonomous_opportunities "
        "(id,revision,policy_revision,source,activity_id,activity_revision,"
        "state,due_at,created_at,updated_at) "
        "VALUES (?,1,?,?,?,?, 'scheduled',?,?,?)",
        (identity, policy_revision, source, activity_id, activity_revision, due_at, now, now),
    )
    return opportunity_view(
        connection.execute(
            "SELECT * FROM autonomous_opportunities WHERE id=?", (identity,)
        ).fetchone()
    )


class AutonomousSources:
    def __init__(self, database, clock=time.time):
        self.database = database
        self.clock = clock

    def create(self, identity, content: AutonomousActivityInput):
        identity = str(UUID(identity))
        values = content.model_dump()
        now = int(self.clock())
        with self.database.connect(write=True) as connection:
            previous = connection.execute(
                "SELECT * FROM autonomous_activities WHERE id=?", (identity,)
            ).fetchone()
            if previous is not None:
                original = connection.execute(
                    "SELECT * FROM autonomous_activity_revisions "
                    "WHERE activity_id=? AND revision=1",
                    (identity,),
                ).fetchone()
                if any(original[key] != value for key, value in values.items()):
                    raise conflict()
                return activity_view(previous)
            connection.execute(
                "INSERT INTO autonomous_activities "
                "(id,revision,title,summary,description,state,created_at,updated_at,origin) "
                "VALUES (?,1,?,?,?,?,?,?,'operator')",
                (
                    identity,
                    content.title,
                    content.summary,
                    content.description,
                    content.state,
                    now,
                    now,
                ),
            )
            self._revision(connection, identity, 1, values, now)
            return activity_view(activity_row(connection, identity))

    def revise(self, identity, content: AutonomousActivityInput, expected_revision):
        identity = str(UUID(identity))
        now = int(self.clock())
        with self.database.connect(write=True) as connection:
            previous = activity_row(connection, identity)
            if previous["revision"] != expected_revision:
                raise conflict()
            now = max(now, previous["updated_at"])
            revision = expected_revision + 1
            values = content.model_dump()
            cancel_scheduled(connection, now, identity)
            connection.execute(
                "UPDATE autonomous_activities SET revision=?,title=?,summary=?,description=?,"
                "state=?,updated_at=? WHERE id=?",
                (
                    revision,
                    content.title,
                    content.summary,
                    content.description,
                    content.state,
                    now,
                    identity,
                ),
            )
            self._revision(connection, identity, revision, values, now)
            return activity_view(activity_row(connection, identity))

    @staticmethod
    def _revision(connection, identity, revision, values, now):
        connection.execute(
            "INSERT INTO autonomous_activity_revisions VALUES (?,?,?,?,?,?,?)",
            (
                identity,
                revision,
                values["title"],
                values["summary"],
                values["description"],
                values["state"],
                now,
            ),
        )

    def schedule(
        self, identity, due_at, policy_revision, *, activity_id=None, activity_revision=None
    ):
        identity = str(UUID(identity))
        if type(due_at) is not int or not 0 <= due_at <= 2**63 - 1:
            raise ValueError("Opportunity time must be an integer Unix epoch")
        if (activity_id is None) != (activity_revision is None):
            raise ValueError("An activity source requires both its identity and revision")
        now = int(self.clock())
        with self.database.connect(write=True) as connection:
            # A retry of the exact frozen source must work even after cancellation or time passing.
            previous = connection.execute(
                "SELECT 1 FROM autonomous_opportunities WHERE id=?", (identity,)
            ).fetchone()
            activity = None
            if activity_id is not None:
                activity_id = str(UUID(activity_id))
                activity = {"id": activity_id, "revision": activity_revision}
            if previous is not None:
                return insert_opportunity(
                    connection, identity, policy_revision, due_at, now, activity
                )
            policy = policy_row(connection)
            if policy is None or policy["revision"] != policy_revision:
                raise conflict()
            if not policy["enabled"]:
                raise ApiError(409, "activity_disabled", "请先明确配置并启用自主活动。")
            if due_at < now:
                raise ValueError("An operator opportunity cannot be backdated")
            if activity is not None:
                row = activity_row(connection, activity_id)
                if row["revision"] != activity_revision or row["state"] != "planned":
                    raise conflict()
            return insert_opportunity(connection, identity, policy_revision, due_at, now, activity)

    def cancel(self, identity, expected_revision):
        identity = str(UUID(identity))
        now = int(self.clock())
        with self.database.connect(write=True) as connection:
            row = connection.execute(
                "SELECT * FROM autonomous_opportunities WHERE id=?", (identity,)
            ).fetchone()
            if row is None:
                raise missing()
            if row["revision"] != expected_revision:
                raise conflict()
            if row["state"] != "scheduled":
                raise ApiError(
                    409,
                    "activity_opportunity_not_pending",
                    "该机会已不在待执行状态，请核对实际尝试。",
                )
            connection.execute(
                "UPDATE autonomous_opportunities SET state='cancelled',revision=revision+1,"
                "updated_at=max(updated_at,?) WHERE id=?",
                (now, identity),
            )
            return opportunity_view(
                connection.execute(
                    "SELECT * FROM autonomous_opportunities WHERE id=?", (identity,)
                ).fetchone()
            )
