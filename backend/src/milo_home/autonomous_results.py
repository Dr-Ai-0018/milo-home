"""Read immutable original activity results; never infer delivery from execution state."""

import hashlib

from .autonomous_admission import execution_row, opportunity_row
from .autonomous_storage import require_access
from .autonomous_turn_result import parse_result
from .errors import ApiError


def sealed_result(connection, attempt_id):
    row = connection.execute(
        "SELECT * FROM autonomous_results WHERE attempt_id=?", (attempt_id,)
    ).fetchone()
    if row is None:
        return None
    execution = execution_row(connection, attempt_id)
    digest = hashlib.sha256(row["result"].encode()).hexdigest()
    if (
        digest != row["result_digest"]
        or digest != execution["validated_result_digest"]
        or row["completed_at"] != execution["terminal_at"]
        or execution["terminal"] != "completed"
    ):
        raise ValueError("Original activity result differs from its validation evidence")
    result = parse_result(row["result"], version=execution["result_version"])
    result.require_scope(
        opportunity_row(connection, execution["opportunity_id"]), row["completed_at"]
    )
    return result


def require_delivery(connection, user_id, attempt_id):
    require_access(connection, user_id)
    # Historical attempts without execution evidence have no delivery facts to project.
    from .autonomous_storage import attempt_row

    attempt_row(connection, attempt_id)
    if (
        connection.execute(
            "SELECT 1 FROM autonomous_execution WHERE attempt_id=?", (attempt_id,)
        ).fetchone()
        is None
    ):
        raise ApiError(503, "autonomous_unavailable", "这次活动尚无原生执行证据。")
    return execution_row(connection, attempt_id)


def read_receipt(database, user_id, attempt_id):
    with database.snapshot() as connection:
        attempt = require_delivery(connection, user_id, attempt_id)
        try:
            result = sealed_result(connection, attempt_id)
        except ValueError as error:
            raise ApiError(503, "autonomous_unavailable", "原活动回执需要核对。") from error
        empty = {
            "attempt_id": attempt_id,
            "state": "pending" if attempt["ended_at"] is None else "unavailable",
            "text": None,
            "choice": None,
            "goal_completed": None,
            "next_check_at": None,
        }
        if result is None:
            return empty
        return {
            **empty,
            "state": "available",
            "text": result.receipt,
            "choice": result.choice,
            "goal_completed": result.goal_completed,
            "next_check_at": result.next_check_at,
        }
