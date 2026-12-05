"""Bridge shared observations and model scope to the retained activity ledger."""

from .activity_billing_store import BillingStore
from .activity_billing_store import configuration as activity_configuration
from .activity_billing_store import registration as activity_registration
from .shared_billing_configuration import configuration, registration, source_identities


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


def pending_legacy_count(connection, *, activity_attempt_id=None):
    if activity_configuration(connection) is None:
        return 0
    return connection.execute(
        "SELECT count(*) FROM autonomous_billing_admissions WHERE reconciled_by IS NULL "
        "AND (? IS NULL OR attempt_id!=?)",
        (activity_attempt_id, activity_attempt_id),
    ).fetchone()[0]


def observe_legacy(database, policy, indexed, now, model):
    # Keep the original registration, observations and months authoritative.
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
