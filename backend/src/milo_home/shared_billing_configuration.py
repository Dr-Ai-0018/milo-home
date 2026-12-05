"""Read shared billing registration without importing stores or execution control."""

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
