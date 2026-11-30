"""Offline billing audit invariants; copied records do not grant execution authority."""

from .activity_billing_models import BillingRegistration, BillingSnapshot, month_at


def billing_constraints_ok(connection):
    try:
        for row in connection.execute("SELECT * FROM autonomous_billing_revisions"):
            BillingRegistration.model_validate_json(row["body"])
        observations = {}
        for row in connection.execute("SELECT * FROM autonomous_billing_observations"):
            snapshot = BillingSnapshot.model_validate_json(row["body"])
            if snapshot.observed_at != row["observed_at"]:
                return False
            observations[row["id"]] = snapshot
        for row in connection.execute("SELECT * FROM autonomous_billing_admissions"):
            snapshot = observations[row["observation_id"]]
            if month_at(row["created_at"]) != row["month"]:
                return False
            if snapshot.observed_at > row["created_at"]:
                return False
            if row["authorized_at"] is not None and row["authorized_at"] < row["created_at"]:
                return False
            if row["reconciled_by"] is not None and row["reconciled_by"] < row["observation_id"]:
                return False
    except (ValueError, KeyError):
        return False
    return True
