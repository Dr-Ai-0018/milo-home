"""Apply an original sealed choice once; retries never resurrect a cancelled opportunity."""

import hashlib
import time
from uuid import NAMESPACE_URL, uuid5

from .autonomous_admission import opportunity_row, require_authorization
from .autonomous_sources import AutonomousSources
from .autonomous_storage import activity_row
from .autonomous_turn_result import AutonomousTurnResult
from .errors import ApiError


class AutonomousChoices:
    def __init__(self, database, clock=time.time):
        self.database = database
        self.clock = clock

    def apply(self, attempt_id):
        now = int(self.clock())
        with self.database.connect(write=True) as connection:
            previous = connection.execute(
                "SELECT * FROM autonomous_applications WHERE attempt_id=?", (attempt_id,)
            ).fetchone()
            if previous is not None:
                return dict(previous)
            row = connection.execute(
                "SELECT a.opportunity_id,r.* FROM autonomous_results r "
                "JOIN autonomous_attempts a ON a.id=r.attempt_id "
                "WHERE a.id=? AND a.state='completed'",
                (attempt_id,),
            ).fetchone()
            if row is None:
                return None
            if now < row["completed_at"]:
                raise ValueError("Original activity completion clock is ahead")
            if hashlib.sha256(row["result"].encode()).hexdigest() != row["result_digest"]:
                raise ValueError("Original sealed activity result differs")
            result = AutonomousTurnResult.model_validate_json(row["result"])
            source = opportunity_row(connection, row["opportunity_id"])
            result.require_scope(source, row["completed_at"])
            policy = self._current_policy(connection, source)
            identity = source["activity_id"] or (
                str(result.intention.id) if result.intention else None
            )
            free_next = identity is None or (
                result.next_check_at is not None and result.choice in {"finish", "set_aside"}
            )
            # An operator's later intention or future source always wins over delayed saving.
            collision = (
                identity is not None
                and source["activity_id"] is None
                and connection.execute(
                    "SELECT 1 FROM autonomous_activities WHERE id=?", (identity,)
                ).fetchone()
                is not None
            )
            pending = connection.execute(
                "SELECT 1 FROM autonomous_opportunities WHERE state IN ('scheduled','claimed') "
                "AND (activity_id=? OR (? AND source='free_choice'))",
                (identity, free_next),
            ).fetchone()
            if policy is None or collision or pending:
                return self._record(connection, row, now, "superseded")
            if now < policy["updated_at"]:
                raise ValueError("Activity authorization clock is ahead")
            activity = self._activity(connection, result, identity, attempt_id, now)
            next_id = self._next(connection, result, row, policy, activity, now)
            return self._record(connection, row, now, "applied", activity, next_id)

    @staticmethod
    def _current_policy(connection, source):
        try:
            return require_authorization(connection, source, starting=False)
        except ApiError:
            return None

    @staticmethod
    def _activity(connection, result, identity, attempt_id, now):
        if identity is None:
            return None
        old = connection.execute(
            "SELECT * FROM autonomous_activities WHERE id=?", (identity,)
        ).fetchone()
        state = {
            "finish": "completed" if result.goal_completed else "closed",
            "set_aside": "set_aside",
        }.get(result.choice, "planned")
        values = (
            result.intention.model_dump(exclude={"id"})
            if result.intention
            else {key: old[key] for key in ("title", "summary", "description")}
        )
        values["state"] = state
        if old is None:
            connection.execute(
                "INSERT INTO autonomous_activities "
                "(id,revision,title,summary,description,state,created_at,updated_at,"
                "origin,origin_attempt_id) "
                "VALUES (?,1,?,?,?,?,?,?,'native_result',?)",
                (
                    identity,
                    values["title"],
                    values["summary"],
                    values["description"],
                    state,
                    now,
                    now,
                    attempt_id,
                ),
            )
            AutonomousSources._revision(connection, identity, 1, values, now)
        elif any(old[key] != value for key, value in values.items()):
            revision = old["revision"] + 1
            connection.execute(
                "UPDATE autonomous_activities SET revision=?,title=?,summary=?,description=?,"
                "state=?,updated_at=? WHERE id=?",
                (
                    revision,
                    values["title"],
                    values["summary"],
                    values["description"],
                    state,
                    now,
                    identity,
                ),
            )
            AutonomousSources._revision(connection, identity, revision, values, now)
        return activity_row(connection, identity)

    @staticmethod
    def _next(connection, result, sealed, policy, activity, now):
        if result.next_check_at is None:
            return None
        identity = str(uuid5(NAMESPACE_URL, "milo-home:activity-next:" + sealed["attempt_id"]))
        selected = activity if activity and activity["state"] == "planned" else None
        connection.execute(
            "INSERT INTO autonomous_opportunities "
            "(id,revision,policy_revision,source,activity_id,activity_revision,state,"
            "due_at,created_at,updated_at,origin_attempt_id) "
            "VALUES (?,1,?,?,?,?, 'scheduled',?,?,?,?)",
            (
                identity,
                policy["revision"],
                "activity" if selected else "free_choice",
                selected["id"] if selected else None,
                selected["revision"] if selected else None,
                result.next_check_at,
                now,
                now,
                sealed["attempt_id"],
            ),
        )
        return identity

    @staticmethod
    def _record(connection, sealed, now, state, activity=None, next_id=None):
        connection.execute(
            "INSERT INTO autonomous_applications VALUES (?,?,?,?,?,?,?)",
            (
                sealed["attempt_id"],
                sealed["result_digest"],
                state,
                activity["id"] if activity else None,
                activity["revision"] if activity else None,
                next_id,
                now,
            ),
        )
        return dict(
            connection.execute(
                "SELECT * FROM autonomous_applications WHERE attempt_id=?", (sealed["attempt_id"],)
            ).fetchone()
        )
