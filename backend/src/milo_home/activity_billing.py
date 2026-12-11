"""Activity billing identity is separate from the immutable original native profile."""

import tomllib

from .activity_billing_models import credential_digest
from .activity_billing_reader import read_snapshot, unavailable
from .activity_billing_store import BillingStore, configuration, registration
from .codex_config import NewawzConfig
from .work_runtime import configured_native_runtime

BILLING_BLOCKS = {
    "activity_billing_unavailable",
    "activity_billing_pending",
    "activity_monthly_budget_exhausted",
}


def configured_activity_runtime(database, args):
    with database.snapshot() as connection:
        row = configuration(connection)
    selected = NewawzConfig.load(args.profile)
    if row is None:
        return selected, configured_native_runtime(database, args.native_home, selected), None
    policy = registration(row)
    if args.profile.resolve() != policy.activity_profile:
        raise ValueError("Activity requires its registered dedicated billing profile")
    original = NewawzConfig.load(policy.native_profile)
    runtime = configured_native_runtime(database, args.native_home, original)
    require_equivalent_profile(original, selected, runtime.native_policy.model)
    return original, runtime, ActivityBilling(runtime, row)


def require_equivalent_profile(original, selected, actual_model):
    if original.model_catalog != selected.model_catalog:
        raise ValueError("Billing profile cannot change the registered model catalogue")
    before = tomllib.loads(original.content.decode())
    after = tomllib.loads(selected.content.decode())
    original_provider = before.pop("model_providers")[before.pop("model_provider")]
    billing_provider = after.pop("model_providers")[after.pop("model_provider")]
    before.pop("model")
    if after.pop("model") != actual_model:
        raise ValueError("Billing profile cannot change the registered execution model")
    for key in ("name", "env_key"):
        original_provider.pop(key)
        billing_provider.pop(key)
    if before != after or original_provider != billing_provider:
        raise ValueError("Billing profile cannot change native routing or execution settings")


class ActivityBilling:
    def __init__(self, runtime, row, *, reader=read_snapshot):
        self.runtime = runtime
        self.row = dict(row)
        self.policy = registration(row)
        self.reader = reader
        self.observation_id = None

    def prepare(self, credential):
        self.observation_id = None
        if not self.policy.enabled or credential_digest(credential) != self.policy.key_sha256:
            raise unavailable()
        snapshot = self.reader(self.policy)
        self.observation_id = self._observe(snapshot)

    def observe(self):
        snapshot = self.reader(self.policy)
        return self._observe(snapshot)

    def _observe(self, snapshot):
        from .shared_billing_legacy import legacy_allowed_models

        model = self.runtime.native_policy.model
        with self.runtime.database.snapshot() as connection:
            try:
                models = legacy_allowed_models(connection, self.policy, model)
            except ValueError:
                raise unavailable() from None
        return BillingStore(self.runtime.database).observe(
            self.row, snapshot, int(self.runtime.clock()), model, allowed_models=models
        )
