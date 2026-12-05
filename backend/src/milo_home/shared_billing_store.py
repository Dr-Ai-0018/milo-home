"""Registration and retained monthly projections; registration never enables a consumer."""

from .activity_billing_store import configuration as activity_configuration
from .activity_billing_store import registration as activity_registration
from .execution_control import execution_busy
from .execution_lock import execution_lock
from .shared_billing_models import SharedBillingRegistration


def configuration(connection):
    if not connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='shared_billing_policy'"
    ).fetchone():
        return None
    return connection.execute(
        "SELECT r.* FROM shared_billing_policy p "
        "JOIN shared_billing_revisions r ON r.revision=p.revision WHERE p.id=1"
    ).fetchone()


def registration(row):
    return SharedBillingRegistration.model_validate_json(row["body"])


def source_identities(policy):
    return {
        (str(source.source_id), source.token_id, source.key_sha256) for source in policy.sources
    }


def require_legacy_source(connection, policy):
    legacy = activity_configuration(connection)
    if legacy is None:
        return
    original = activity_registration(legacy)
    if (str(original.source_id), original.token_id, original.key_sha256) not in source_identities(
        policy
    ) or original.quota_per_usd != policy.quota_per_usd:
        raise ValueError("Shared billing must retain the original activity billing source")


def legacy_allowed_models(connection, legacy, model):
    row = configuration(connection)
    if row is None:
        return (model,)
    policy = registration(row)
    source = next(
        (
            item
            for item in policy.sources
            if (item.source_id, item.token_id, item.key_sha256)
            == (legacy.source_id, legacy.token_id, legacy.key_sha256)
        ),
        None,
    )
    if source is None or model not in source.allowed_models:
        raise ValueError("Activity model is outside the registered shared billing scope")
    return tuple(source.allowed_models)


class SharedBillingStore:
    def __init__(self, database):
        self.database = database

    def configure(self, policy, expected_revision, now):
        if not isinstance(policy, SharedBillingRegistration):
            raise ValueError("Explicit shared billing registration required")
        identity = self.database.path.stat()
        with execution_lock(self.database), self.database.connect(write=True) as connection:
            if not connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='shared_billing_policy'"
            ).fetchone():
                raise ValueError("Explicitly migrate the isolated database before registration")
            previous = configuration(connection)
            if (previous["revision"] if previous else 0) != expected_revision:
                raise ValueError("Shared billing registration revision changed")
            if execution_busy(connection):
                raise ValueError("Wait for the original execution before configuring billing")
            require_legacy_source(connection, policy)
            if previous:
                old = registration(previous)
                if (
                    source_identities(old) != source_identities(policy)
                    or old.quota_per_usd != policy.quota_per_usd
                ):
                    raise ValueError("Billing source rotation requires explicit reconciliation")
                if now < previous["created_at"]:
                    raise ValueError("Shared billing clock moved backwards")
            revision = expected_revision + 1
            connection.execute(
                "INSERT INTO shared_billing_revisions VALUES (?,?,?,?,?)",
                (revision, policy.model_dump_json(), identity.st_dev, identity.st_ino, now),
            )
            connection.execute(
                "INSERT INTO shared_billing_policy VALUES (1,?) "
                "ON CONFLICT(id) DO UPDATE SET revision=excluded.revision",
                (revision,),
            )
        return {"revision": revision, "enabled": policy.enabled}

    def observe(self, row, snapshots, now, model):
        from .shared_billing_observations import observe

        return observe(self.database, row, snapshots, now, model)

    def summary(self, now):
        from .activity_billing_models import month_at

        with self.database.snapshot() as connection:
            row = configuration(connection)
            if row is None:
                return {"configured": False}
            policy = registration(row)
            month = month_at(now)
            actual = connection.execute(
                "SELECT sum(quota),count(*) FROM shared_billing_months WHERE month=?", (month,)
            ).fetchone()
            latest = connection.execute(
                "SELECT observed_at FROM shared_billing_observations ORDER BY id DESC LIMIT 1"
            ).fetchone()
            pending = connection.execute(
                "SELECT count(*) FROM shared_billing_admissions WHERE reconciled_by IS NULL"
            ).fetchone()[0]
            legacy = activity_configuration(connection)
            legacy_pending = (
                connection.execute(
                    "SELECT count(*) FROM autonomous_billing_admissions WHERE reconciled_by IS NULL"
                ).fetchone()[0]
                if legacy
                else 0
            )
            return {
                "configured": True,
                "revision": row["revision"],
                "enabled": policy.enabled,
                "month": month,
                "timezone": "Asia/Shanghai",
                "limit_quota": policy.monthly_limit_quota,
                "quota_per_usd": policy.quota_per_usd,
                "source_count": len(policy.sources),
                "observed_quota": actual[0] if actual[1] == len(policy.sources) else None,
                "observed_at": latest[0] if latest else None,
                "pending_admissions": pending,
                "legacy_pending_admissions": legacy_pending,
            }
