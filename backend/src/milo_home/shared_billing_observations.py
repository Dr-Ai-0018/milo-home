"""Validate complete authoritative observations before recording monotone per-token months."""

from .activity_billing_models import month_at
from .activity_billing_store import BillingStore
from .activity_billing_store import configuration as activity_configuration
from .activity_billing_store import registration as activity_registration
from .shared_billing_models import SharedBillingObservation
from .shared_billing_store import configuration, registration, require_legacy_source


def validate_snapshots(policy, snapshots, now, model):
    from .shared_billing_permits import unavailable

    indexed = {f"{item.source_id}:{item.token_id}": item for item in snapshots}
    if len(indexed) != len(snapshots) or set(indexed) != {source.key for source in policy.sources}:
        raise unavailable()
    for source in policy.sources:
        item = indexed[source.key]
        if (
            item.key_sha256 != source.key_sha256
            or item.quota_per_usd != policy.quota_per_usd
            or not item.enabled
            or item.unlimited
            or item.available_quota <= 0
            or item.expires_at != -1
            and item.expires_at <= now
            or not 0 <= now - item.observed_at <= policy.max_age_seconds
            or any(value not in source.allowed_models for value in item.models)
            or item.used_quota != item.total
            or any(month.month > month_at(now) for month in item.months)
        ):
            raise unavailable()
    if sum(item.total for item in snapshots) > 2**63 - 1:
        raise unavailable()
    return indexed


def observe(database, row, snapshots, now, model):
    from .shared_billing_permits import reconcile, unavailable

    policy = registration(row)
    identity = database.path.stat()
    if not policy.enabled or (identity.st_dev, identity.st_ino) != (
        row["database_device"],
        row["database_inode"],
    ):
        raise unavailable()
    indexed = validate_snapshots(policy, snapshots, now, model)
    # Keep the original activity ledger and its unsettled permits authoritative.
    # This does not copy or replace any old registration, observation or month.
    with database.snapshot() as connection:
        require_legacy_source(connection, policy)
        legacy = activity_configuration(connection)
    if legacy:
        original = activity_registration(legacy)
        selected = indexed[f"{original.source_id}:{original.token_id}"]
        source = next(
            item
            for item in policy.sources
            if item.key == f"{original.source_id}:{original.token_id}"
        )
        BillingStore(database).observe(
            legacy, selected, now, model, allowed_models=source.allowed_models
        )
    observation = SharedBillingObservation(
        version=1,
        observed_at=min(item.observed_at for item in snapshots),
        snapshots=snapshots,
    )
    with database.connect(write=True) as connection:
        if dict(configuration(connection) or {}) != dict(row):
            raise unavailable()
        previous = connection.execute(
            "SELECT * FROM shared_billing_observations ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if previous:
            before = SharedBillingObservation.model_validate_json(previous["body"])
            old = {f"{item.source_id}:{item.token_id}": item for item in before.snapshots}
            for key, item in indexed.items():
                prior = old.get(key)
                if prior and (
                    item.observed_at < prior.observed_at
                    or item.total < prior.total
                    or item.log_count < prior.log_count
                ):
                    raise unavailable()
        for previous in connection.execute("SELECT * FROM shared_billing_months"):
            snapshot = indexed.get(previous["source_key"])
            current = (
                next((item for item in snapshot.months if item.month == previous["month"]), None)
                if snapshot
                else None
            )
            if current is None:
                if previous["quota"] or previous["log_count"]:
                    raise unavailable()
            elif (
                current.quota < previous["quota"]
                or current.log_count < previous["log_count"]
                or current.max_log_id < previous["max_log_id"]
                or snapshot.observed_at < previous["observed_at"]
            ):
                raise unavailable()
        observation_id = connection.execute(
            "INSERT INTO shared_billing_observations(revision,observed_at,body) VALUES (?,?,?)",
            (row["revision"], observation.observed_at, observation.model_dump_json()),
        ).lastrowid
        for source in policy.sources:
            snapshot = indexed[source.key]
            for item in snapshot.months:
                connection.execute(
                    "INSERT INTO shared_billing_months VALUES (?,?,?,?,?,?) "
                    "ON CONFLICT(source_key,month) DO UPDATE SET quota=excluded.quota,"
                    "log_count=excluded.log_count,max_log_id=excluded.max_log_id,"
                    "observed_at=excluded.observed_at",
                    (
                        source.key,
                        item.month,
                        item.quota,
                        item.log_count,
                        item.max_log_id,
                        snapshot.observed_at,
                    ),
                )
            connection.execute(
                "INSERT OR IGNORE INTO shared_billing_months VALUES (?,?,0,0,0,?)",
                (source.key, month_at(now), snapshot.observed_at),
            )
        reconcile(connection, indexed, observation_id, policy, now)
    return observation_id
