"""Offline audit of retained billing evidence; never reads a credential or gateway."""

from .activity_billing_models import month_at
from .shared_billing_models import SharedBillingObservation, SharedBillingRegistration


def shared_billing_constraints_ok(connection):
    try:
        policies = {
            row["revision"]: SharedBillingRegistration.model_validate_json(row["body"])
            for row in connection.execute("SELECT * FROM shared_billing_revisions")
        }
        observations = {}
        for row in connection.execute("SELECT * FROM shared_billing_observations"):
            observation = SharedBillingObservation.model_validate_json(row["body"])
            policy = policies[row["revision"]]
            sources = {source.key: source for source in policy.sources}
            snapshots = {
                f"{item.source_id}:{item.token_id}": item for item in observation.snapshots
            }
            if (
                len(snapshots) != len(observation.snapshots)
                or set(snapshots) != set(sources)
                or row["observed_at"] != observation.observed_at
                or observation.observed_at != min(item.observed_at for item in snapshots.values())
                or any(
                    item.key_sha256 != sources[key].key_sha256
                    or item.quota_per_usd != policy.quota_per_usd
                    or item.used_quota != item.total
                    or any(model not in sources[key].allowed_models for model in item.models)
                    for key, item in snapshots.items()
                )
            ):
                return False
            observations[row["id"]] = observation
        for row in connection.execute("SELECT * FROM shared_billing_admissions"):
            observation = observations[row["observation_id"]]
            if (
                row["month"] != month_at(row["created_at"])
                or observation.observed_at > row["created_at"]
                or row["source_key"]
                not in {f"{item.source_id}:{item.token_id}" for item in observation.snapshots}
                or row["authorized_at"] is not None
                and row["authorized_at"] < row["created_at"]
                or row["reconciled_by"] is not None
                and row["reconciled_by"] < row["observation_id"]
            ):
                return False
    except (ValueError, KeyError):
        return False
    return True
