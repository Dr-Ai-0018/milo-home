"""Account-scoped, read-only projections; never infer execution from a due source."""

import time

from .autonomous_storage import (
    ACTIVE_ATTEMPTS,
    activity_row,
    activity_view,
    attempt_row,
    attempt_view,
    next_opportunity,
    observation,
    opportunity_view,
    policy_row,
    policy_view,
    require_access,
)


class AutonomousQueries:
    def __init__(self, database, clock=time.time):
        self.database = database
        self.clock = clock

    def overview(self, user_id):
        now = int(self.clock())
        with self.database.snapshot() as connection:
            require_access(connection, user_id)
            policy = policy_row(connection)
            next_ = next_opportunity(connection)
            active = connection.execute(
                "SELECT a.*,o.activity_id FROM autonomous_attempts a "
                "JOIN autonomous_opportunities o ON o.id=a.opportunity_id "
                f"WHERE a.state IN {ACTIVE_ATTEMPTS} LIMIT 1"
            ).fetchone()
            if policy is None or not policy["enabled"]:
                readiness = {"state": "blocked", "reason": "disabled"}
            elif policy["starts_paused"]:
                readiness = {"state": "blocked", "reason": "paused"}
            elif next_ is None:
                readiness = {"state": "waiting", "reason": "no_opportunity"}
            elif next_["due_at"] > now:
                readiness = {"state": "waiting", "reason": "not_due"}
            else:
                # U3 will supply actual service, schedule, budget and occupancy evidence.
                readiness = {"state": "blocked", "reason": "service_unavailable"}
            return {
                **observation(now),
                "policy": policy_view(policy),
                "service": {**observation(now), "state": "disabled", "reason": "not_registered"},
                "readiness": readiness,
                "next_opportunity": opportunity_view(next_),
                "current_attempt": attempt_view(active, now),
            }

    def activities(self, user_id, before=None, limit=20):
        with self.database.snapshot() as connection:
            require_access(connection, user_id)
            rows = connection.execute(
                "SELECT * FROM autonomous_activities WHERE (? IS NULL OR sequence<?) "
                "ORDER BY sequence DESC LIMIT ?",
                (before, before, limit + 1),
            ).fetchall()
            return {
                "activities": [activity_view(row) for row in rows[:limit]],
                "next_before": rows[limit - 1]["sequence"] if len(rows) > limit else None,
            }

    def activity(self, user_id, identity):
        now = int(self.clock())
        with self.database.snapshot() as connection:
            require_access(connection, user_id)
            row = activity_row(connection, identity)
            latest = connection.execute(
                "SELECT a.*,o.activity_id FROM autonomous_attempts a "
                "JOIN autonomous_opportunities o ON o.id=a.opportunity_id "
                "WHERE o.activity_id=? OR a.id=? ORDER BY a.sequence DESC LIMIT 1",
                (identity, row["origin_attempt_id"]),
            ).fetchone()
            return {
                **activity_view(row),
                "description": row["description"],
                "next_opportunity": opportunity_view(next_opportunity(connection, identity)),
                "latest_attempt": attempt_view(latest, now),
            }

    def attempts(self, user_id, identity, before=None, limit=20):
        now = int(self.clock())
        with self.database.snapshot() as connection:
            require_access(connection, user_id)
            activity = activity_row(connection, identity)
            rows = connection.execute(
                "SELECT a.*,o.activity_id FROM autonomous_attempts a "
                "JOIN autonomous_opportunities o ON o.id=a.opportunity_id "
                "WHERE (o.activity_id=? OR a.id=?) AND (? IS NULL OR a.sequence<?) "
                "ORDER BY a.sequence DESC LIMIT ?",
                (identity, activity["origin_attempt_id"], before, before, limit + 1),
            ).fetchall()
            return {
                "attempts": [attempt_view(row, now) for row in rows[:limit]],
                "next_before": rows[limit - 1]["sequence"] if len(rows) > limit else None,
            }

    def attempt(self, user_id, identity):
        with self.database.snapshot() as connection:
            require_access(connection, user_id)
            return attempt_view(attempt_row(connection, identity), int(self.clock()))
