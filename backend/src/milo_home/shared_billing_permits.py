"""Atomic per-turn money admissions, kept separate from in-flight stop decisions."""

from .activity_billing_models import month_at
from .activity_billing_store import configuration as activity_configuration
from .errors import ApiError
from .shared_billing_models import SharedBillingObservation
from .shared_billing_store import configuration, registration

BILLING_BLOCKS = {
    "shared_billing_unavailable",
    "shared_billing_pending",
    "shared_monthly_budget_exhausted",
}
KINDS = {
    "reply": "reply_run_id",
    "work": "work_permit_id",
    "activity": "activity_attempt_id",
}


def unavailable(code="shared_billing_unavailable"):
    return ApiError(503, code, "共同费用尚未核清或额度已用完，暂不开始新一轮；原结果仍可读取。")


def current_month_quota(connection, policy, now):
    rows = connection.execute(
        "SELECT source_key,quota FROM shared_billing_months WHERE month=?", (month_at(now),)
    ).fetchall()
    if {row["source_key"] for row in rows} != {source.key for source in policy.sources}:
        return None
    return sum(row["quota"] for row in rows)


def pending_elsewhere(connection, *, own_shared=None, activity_attempt_id=None):
    query = "SELECT 1 FROM shared_billing_admissions WHERE reconciled_by IS NULL"
    parameters = ()
    if own_shared is not None:
        query += " AND (kind!=? OR execution_id!=?)"
        parameters = own_shared
    if connection.execute(query + " LIMIT 1", parameters).fetchone():
        return True
    return bool(
        activity_configuration(connection)
        and connection.execute(
            "SELECT 1 FROM autonomous_billing_admissions WHERE reconciled_by IS NULL "
            "AND (? IS NULL OR attempt_id!=?) LIMIT 1",
            (activity_attempt_id, activity_attempt_id),
        ).fetchone()
    )


def check_available(connection, row, observation_id, now, *, activity_attempt_id=None):
    policy = registration(row)
    current = configuration(connection)
    observed = connection.execute(
        "SELECT * FROM shared_billing_observations WHERE id=?", (observation_id,)
    ).fetchone()
    if (
        not policy.enabled
        or dict(current or {}) != dict(row)
        or observed is None
        or observed["revision"] != row["revision"]
        or not 0 <= now - observed["observed_at"] <= policy.max_age_seconds
    ):
        raise unavailable()
    if pending_elsewhere(connection, activity_attempt_id=activity_attempt_id):
        raise unavailable("shared_billing_pending")
    actual = current_month_quota(connection, policy, now)
    if actual is None:
        raise unavailable()
    if actual >= policy.monthly_limit_quota:
        raise unavailable("shared_monthly_budget_exhausted")


def reserve(connection, billing, kind, execution_id, now):
    if kind not in KINDS:
        raise ValueError("Unknown shared billing execution kind")
    row = configuration(connection)
    if row is None:
        return
    if billing is None or billing.row != dict(row) or billing.observation_id is None:
        raise unavailable()
    check_available(
        connection,
        row,
        billing.observation_id,
        now,
        activity_attempt_id=execution_id if kind == "activity" else None,
    )
    connection.execute(
        "INSERT INTO shared_billing_admissions "
        "(kind,execution_id," + KINDS[kind] + ",source_key,observation_id,month,created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (
            kind,
            execution_id,
            execution_id,
            billing.source_key,
            billing.observation_id,
            month_at(now),
            now,
        ),
    )


def authorize(connection, kind, execution_id, now):
    row = configuration(connection)
    if row is None:
        return True
    policy = registration(row)
    permit = connection.execute(
        "SELECT a.*,o.revision,o.observed_at FROM shared_billing_admissions a "
        "JOIN shared_billing_observations o ON o.id=a.observation_id "
        "WHERE a.kind=? AND a.execution_id=?",
        (kind, execution_id),
    ).fetchone()
    if (
        not policy.enabled
        or permit is None
        or permit["authorized_at"] is not None
        or permit["reconciled_by"] is not None
        or permit["revision"] != row["revision"]
        or permit["month"] != month_at(now)
        or not 0 <= now - permit["observed_at"] <= policy.max_age_seconds
    ):
        return False
    actual = current_month_quota(connection, policy, now)
    if (
        actual is None
        or actual >= policy.monthly_limit_quota
        or pending_elsewhere(
            connection,
            own_shared=(kind, execution_id),
            activity_attempt_id=execution_id if kind == "activity" else None,
        )
    ):
        return False
    return (
        connection.execute(
            "UPDATE shared_billing_admissions SET authorized_at=? "
            "WHERE kind=? AND execution_id=? AND authorized_at IS NULL",
            (now, kind, execution_id),
        ).rowcount
        == 1
    )


def completion(connection, row):
    if row["kind"] == "reply":
        origin = connection.execute(
            "SELECT ended_at FROM runs WHERE id=? AND status IN "
            "('succeeded','failed','cancelled','timed_out')",
            (row["execution_id"],),
        ).fetchone()
    elif row["kind"] == "work":
        origin = connection.execute(
            "SELECT p.ended_at FROM execution_permits p "
            "JOIN execution_windows w ON w.id=p.window_id "
            "WHERE p.id=? AND p.state IN ('finished','cancelled') AND w.state='closed'",
            (row["execution_id"],),
        ).fetchone()
    else:
        origin = connection.execute(
            "SELECT ended_at FROM autonomous_attempts WHERE id=? AND state IN "
            "('completed','failed','cancelled','timed_out')",
            (row["execution_id"],),
        ).fetchone()
    return origin[0] if origin else None


def reconcile(connection, indexed, observation_id, policy, now):
    for row in connection.execute(
        "SELECT * FROM shared_billing_admissions WHERE reconciled_by IS NULL"
    ).fetchall():
        ended = completion(connection, row)
        if ended is None:
            continue
        ready = row["authorized_at"] is None
        if not ready:
            original = connection.execute(
                "SELECT body FROM shared_billing_observations WHERE id=?", (row["observation_id"],)
            ).fetchone()
            before = SharedBillingObservation.model_validate_json(original[0])
            previous = next(
                item
                for item in before.snapshots
                if f"{item.source_id}:{item.token_id}" == row["source_key"]
            )
            current = indexed[row["source_key"]]
            ready = (
                now >= ended + policy.settlement_seconds
                and current.log_count > previous.log_count
                and current.total >= previous.total
            )
        if ready:
            connection.execute(
                "UPDATE shared_billing_admissions SET reconciled_by=? "
                "WHERE kind=? AND execution_id=?",
                (observation_id, row["kind"], row["execution_id"]),
            )
