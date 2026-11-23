"""Monotone execution facts, durable stops and settlement; never sends a native input."""

import time
from uuid import UUID, uuid4

from .autonomous_admission import execution_row, opportunity_row
from .autonomous_storage import attempt_row, conflict, require_access
from .errors import ApiError
from .execution_budget import latest_execution_time

TERMINAL = {"completed", "failed", "cancelled", "timed_out"}


class AutonomousExecutionStore:
    def __init__(self, database, clock=time.time):
        self.database = database
        self.clock = clock

    def get(self, attempt_id):
        with self.database.snapshot() as connection:
            return dict(execution_row(connection, attempt_id))

    def fact(self, attempt_id, **facts):
        allowed = {
            "request_id",
            "accepted_turn_id",
            "terminal",
            "terminal_at",
            "stop_confirmed_at",
            "validated_result_digest",
        }
        if not facts or not set(facts).issubset(allowed):
            raise ValueError("Only monotone native facts may be recorded")
        with self.database.connect(write=True) as connection:
            row = execution_row(connection, attempt_id)
            if any(row[key] is not None and row[key] != value for key, value in facts.items()):
                raise ApiError(409, "activity_evidence_conflict", "原活动执行事实需要核对。")
            columns = ",".join(key + "=?" for key in facts)
            connection.execute(
                "UPDATE autonomous_execution SET " + columns + " WHERE attempt_id=?",
                (*facts.values(), attempt_id),
            )

    def mark_unknown(self, attempt_id):
        with self.database.connect(write=True) as connection:
            connection.execute(
                "UPDATE autonomous_attempts SET state='needs_reconciliation',revision=revision+1 "
                "WHERE id=? AND ended_at IS NULL AND state!='needs_reconciliation'",
                (attempt_id,),
            )

    def request_internal_stop(self, attempt_id, reason="cancelled"):
        if reason not in {
            "cancelled",
            "timed_out",
            "policy_changed",
            "schedule_closed",
            "clock_rewind",
        }:
            raise ValueError("Invalid activity stop reason")
        with self.database.connect(write=True) as connection:
            self._stop(connection, attempt_id, int(self.clock()), reason)

    @staticmethod
    def _stop(connection, attempt_id, now, reason):
        connection.execute(
            "UPDATE autonomous_attempts SET state=CASE WHEN state='needs_reconciliation' "
            "THEN state WHEN started_at IS NULL THEN 'reserved' ELSE 'stopping' END,"
            "stop_requested_at=coalesce(stop_requested_at,?),"
            "stop_reason=coalesce(stop_reason,?),revision=revision+1 "
            "WHERE id=? AND ended_at IS NULL AND stop_requested_at IS NULL",
            (now, reason, attempt_id),
        )

    def request_stop(self, user_id, attempt_id, expected_revision, client_key):
        client_key = str(UUID(client_key))
        now = int(self.clock())
        with self.database.connect(write=True) as connection:
            require_access(connection, user_id)
            attempt_row(connection, attempt_id)
            if (
                connection.execute(
                    "SELECT 1 FROM autonomous_execution WHERE attempt_id=?", (attempt_id,)
                ).fetchone()
                is None
            ):
                raise ApiError(503, "autonomous_unavailable", "这次活动尚无原生执行证据。")
            row = execution_row(connection, attempt_id)
            previous = connection.execute(
                "SELECT * FROM autonomous_stops WHERE user_id=? AND client_key=?",
                (user_id, client_key),
            ).fetchone()
            if previous is not None:
                if (
                    previous["attempt_id"] != attempt_id
                    or previous["expected_revision"] != expected_revision
                ):
                    raise ApiError(
                        409, "activity_idempotency_conflict", "这个操作编号已经用于另一项操作。"
                    )
                return self._stop_receipt(previous, row)
            if row["revision"] != expected_revision:
                raise conflict()
            operation_id = str(uuid4())
            connection.execute(
                "INSERT INTO autonomous_stops VALUES (?,?,?,?,?,?)",
                (operation_id, user_id, client_key, attempt_id, expected_revision, now),
            )
            self._stop(connection, attempt_id, now, "cancelled")
            saved = connection.execute(
                "SELECT * FROM autonomous_stops WHERE operation_id=?", (operation_id,)
            ).fetchone()
            return self._stop_receipt(saved, execution_row(connection, attempt_id))

    @staticmethod
    def _stop_receipt(request, attempt):
        confirmed = attempt["stop_confirmed_at"]
        return {
            "operation_id": request["operation_id"],
            "attempt_id": request["attempt_id"],
            "state": "confirmed" if confirmed is not None else "requested",
            "requested_at": request["requested_at"],
            "confirmed_at": max(confirmed, request["requested_at"])
            if confirmed is not None
            else None,
        }

    def settle(self, attempt_id, *, delivery_known, outcome, failure_reason=None):
        if type(delivery_known) is not bool or outcome not in TERMINAL:
            raise ValueError("Settlement needs an explicit known outcome")
        now = int(self.clock())
        with self.database.connect(write=True) as connection:
            row = execution_row(connection, attempt_id)
            if row["state"] in TERMINAL:
                return row["state"]
            latest = latest_execution_time(connection)
            confirmed = row["stop_confirmed_at"] is not None or row["request_id"] is None
            latest_fact = max(row["terminal_at"] or 0, row["stop_confirmed_at"] or 0, latest or 0)
            if not delivery_known or not confirmed or now < latest_fact:
                connection.execute(
                    "UPDATE autonomous_attempts SET state='needs_reconciliation',"
                    "revision=revision+1 WHERE id=?",
                    (attempt_id,),
                )
                return "needs_reconciliation"
            ended_at = row["stop_confirmed_at"] if row["stop_confirmed_at"] is not None else now
            if row["stop_reason"] == "timed_out" or ended_at >= row["deadline_at"]:
                outcome = "timed_out"
            elif row["stop_reason"]:
                outcome = "cancelled"
            source = opportunity_row(connection, row["opportunity_id"])
            connection.execute(
                "UPDATE autonomous_attempts SET state=?,ended_at=?,failure_reason=?,"
                "revision=revision+1 WHERE id=?",
                (outcome, ended_at, failure_reason, attempt_id),
            )
            if source["state"] == "claimed":
                connection.execute(
                    "UPDATE autonomous_opportunities SET state='consumed',revision=revision+1,"
                    "updated_at=? WHERE id=?",
                    (now, source["id"]),
                )
            return outcome
