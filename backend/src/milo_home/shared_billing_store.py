"""Registration and retained monthly projections; registration never enables a consumer."""

from .execution_control import execution_busy
from .execution_lock import execution_lock
from .shared_billing_configuration import configuration as configuration
from .shared_billing_configuration import registration as registration
from .shared_billing_configuration import source_identities as source_identities
from .shared_billing_legacy import legacy_allowed_models as legacy_allowed_models
from .shared_billing_legacy import pending_legacy_count
from .shared_billing_legacy import require_legacy_source as require_legacy_source
from .shared_billing_models import SharedBillingRegistration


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
            legacy_pending = pending_legacy_count(connection)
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
