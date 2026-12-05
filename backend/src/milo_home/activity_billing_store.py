"""Durable monthly observations and permits share the original business transaction."""

from .activity_billing_models import BillingRegistration, BillingSnapshot, month_at
from .activity_billing_reader import unavailable
from .errors import ApiError
from .execution_control import execution_busy
from .execution_lock import execution_lock


def configuration(connection):
    if connection.execute("PRAGMA user_version").fetchone()[0] < 41:
        return None
    return connection.execute(
        "SELECT r.* FROM autonomous_billing_policy p "
        "JOIN autonomous_billing_revisions r ON r.revision=p.revision WHERE p.id=1"
    ).fetchone()


def registration(row):
    return BillingRegistration.model_validate_json(row["body"])


class BillingStore:
    def __init__(self, database):
        self.database = database

    def configure(self, policy, expected_revision, now):
        identity = self.database.path.stat()
        with execution_lock(self.database), self.database.connect(write=True) as connection:
            old = configuration(connection)
            if (old["revision"] if old else 0) != expected_revision:
                raise ValueError("Billing registration revision changed")
            if execution_busy(connection):
                raise ValueError("Wait for the original execution before configuring billing")
            if old:
                previous = registration(old)
                # Token rotation needs its own combined ledger, never a silent fresh allowance.
                for key in ("source_id", "token_id", "key_sha256", "quota_per_usd"):
                    if getattr(previous, key) != getattr(policy, key):
                        raise ValueError("Billing source rotation requires explicit reconciliation")
                if now < old["created_at"]:
                    raise ValueError("Billing clock moved backwards")
            revision = expected_revision + 1
            connection.execute(
                "INSERT INTO autonomous_billing_revisions VALUES (?,?,?,?,?)",
                (revision, policy.model_dump_json(), identity.st_dev, identity.st_ino, now),
            )
            connection.execute(
                "INSERT INTO autonomous_billing_policy VALUES (1,?) "
                "ON CONFLICT(id) DO UPDATE SET revision=excluded.revision",
                (revision,),
            )
        return {"revision": revision, "enabled": policy.enabled}

    def observe(self, row, snapshot, now, model, *, allowed_models=None):
        policy = registration(row)
        models = (model,) if allowed_models is None else tuple(allowed_models)
        identity = self.database.path.stat()
        if (
            (identity.st_dev, identity.st_ino) != (row["database_device"], row["database_inode"])
            or snapshot.source_id != policy.source_id
            or snapshot.token_id != policy.token_id
            or snapshot.key_sha256 != policy.key_sha256
            or snapshot.quota_per_usd != policy.quota_per_usd
            or not snapshot.enabled
            or snapshot.unlimited
            or snapshot.available_quota <= 0
            or snapshot.expires_at != -1
            and snapshot.expires_at <= now
            or not 0 <= now - snapshot.observed_at <= policy.max_age_seconds
            or not models
            or any(item not in models for item in snapshot.models)
            or snapshot.used_quota != snapshot.total
        ):
            raise unavailable()
        current_month = month_at(now)
        months = {item.month: item for item in snapshot.months}
        if any(month > current_month for month in months):
            raise unavailable()
        with self.database.connect(write=True) as connection:
            if dict(configuration(connection) or {}) != dict(row):
                raise unavailable()
            latest = connection.execute(
                "SELECT * FROM autonomous_billing_observations ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if latest:
                previous = BillingSnapshot.model_validate_json(latest["body"])
                if (
                    snapshot.observed_at < previous.observed_at
                    or snapshot.total < previous.total
                    or snapshot.log_count < previous.log_count
                ):
                    raise unavailable()
            for previous in connection.execute("SELECT * FROM autonomous_billing_months"):
                item = months.get(previous["month"])
                if item is None:
                    if previous["quota"] or previous["log_count"]:
                        raise unavailable()
                elif (
                    item.quota < previous["quota"]
                    or item.log_count < previous["log_count"]
                    or item.max_log_id < previous["max_log_id"]
                ):
                    raise unavailable()
            observation_id = connection.execute(
                "INSERT INTO autonomous_billing_observations(revision,observed_at,body) "
                "VALUES (?,?,?)",
                (row["revision"], snapshot.observed_at, snapshot.model_dump_json()),
            ).lastrowid
            for item in snapshot.months:
                connection.execute(
                    "INSERT INTO autonomous_billing_months VALUES (?,?,?,?,?) "
                    "ON CONFLICT(month) DO UPDATE SET quota=excluded.quota,"
                    "log_count=excluded.log_count,max_log_id=excluded.max_log_id,"
                    "observed_at=excluded.observed_at",
                    (item.month, item.quota, item.log_count, item.max_log_id, snapshot.observed_at),
                )
            connection.execute(
                "INSERT OR IGNORE INTO autonomous_billing_months VALUES (?,0,0,0,?)",
                (current_month, snapshot.observed_at),
            )
            reconcile(connection, snapshot, observation_id, policy, now)
        return observation_id

    def summary(self, now):
        with self.database.snapshot() as connection:
            row = configuration(connection)
            if row is None:
                return {"configured": False}
            policy = registration(row)
            month = month_at(now)
            actual = connection.execute(
                "SELECT * FROM autonomous_billing_months WHERE month=?", (month,)
            ).fetchone()
            pending = connection.execute(
                "SELECT count(*) FROM autonomous_billing_admissions WHERE reconciled_by IS NULL"
            ).fetchone()[0]
            return {
                "configured": True,
                "revision": row["revision"],
                "enabled": policy.enabled,
                "month": month,
                "timezone": "Asia/Shanghai",
                "limit_quota": policy.monthly_limit_quota,
                "quota_per_usd": policy.quota_per_usd,
                "observed_quota": actual["quota"] if actual else None,
                "observed_at": actual["observed_at"] if actual else None,
                "pending_admissions": pending,
            }


def reconcile(connection, snapshot, observation_id, policy, now):
    rows = connection.execute(
        "SELECT b.*,a.state,a.ended_at,e.request_id,e.authorized_at AS native_authorized "
        "FROM autonomous_billing_admissions b JOIN autonomous_attempts a ON a.id=b.attempt_id "
        "JOIN autonomous_execution e ON e.attempt_id=a.id WHERE b.reconciled_by IS NULL"
    ).fetchall()
    for row in rows:
        if row["ended_at"] is None or row["state"] == "needs_reconciliation":
            continue
        if row["request_id"] is None and row["native_authorized"] is None:
            ready = True  # Proven pre-send failure, not a delayed upstream result.
        else:
            before = connection.execute(
                "SELECT body FROM autonomous_billing_observations WHERE id=?",
                (row["observation_id"],),
            ).fetchone()
            original = BillingSnapshot.model_validate_json(before[0])
            ready = (
                now >= row["ended_at"] + policy.settlement_seconds
                and snapshot.log_count > original.log_count
                and snapshot.total >= original.total
            )
        if ready:
            connection.execute(
                "UPDATE autonomous_billing_admissions SET reconciled_by=? WHERE attempt_id=?",
                (observation_id, row["attempt_id"]),
            )


def require_permit(connection, attempt_id, now):
    row = configuration(connection)
    if row is None:
        return True
    policy = registration(row)
    permit = connection.execute(
        "SELECT b.*,o.observed_at,o.revision FROM autonomous_billing_admissions b "
        "JOIN autonomous_billing_observations o ON o.id=b.observation_id "
        "WHERE b.attempt_id=?",
        (attempt_id,),
    ).fetchone()
    return bool(
        policy.enabled
        and permit is not None
        and permit["revision"] == row["revision"]
        and permit["month"] == month_at(now)
        and 0 <= now - permit["observed_at"] <= policy.max_age_seconds
    )


def reserve_permit(connection, billing, attempt_id, now):
    row = configuration(connection)
    if row is None:
        return
    if billing is None or billing.observation_id is None or not registration(row).enabled:
        raise unavailable()
    month = month_at(now)
    policy = registration(row)
    observed = connection.execute(
        "SELECT * FROM autonomous_billing_observations WHERE id=?", (billing.observation_id,)
    ).fetchone()
    if (
        observed is None
        or observed["revision"] != row["revision"]
        or not 0 <= now - observed["observed_at"] <= policy.max_age_seconds
    ):
        raise unavailable()
    if connection.execute(
        "SELECT 1 FROM autonomous_billing_admissions WHERE reconciled_by IS NULL LIMIT 1"
    ).fetchone():
        raise unavailable("activity_billing_pending")
    actual = connection.execute(
        "SELECT quota FROM autonomous_billing_months WHERE month=?", (month,)
    ).fetchone()
    if actual is None:
        raise unavailable()
    if actual["quota"] >= policy.monthly_limit_quota:
        raise ApiError(
            409, "activity_monthly_budget_exhausted", "本月活动费用已到上限，下月再开工。"
        )
    connection.execute(
        "INSERT INTO autonomous_billing_admissions(attempt_id,observation_id,month,created_at) "
        "VALUES (?,?,?,?)",
        (attempt_id, billing.observation_id, month, now),
    )
