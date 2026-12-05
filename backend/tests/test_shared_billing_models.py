"""Model authorization belongs to the registered token, independently of the caller."""

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from shared_billing_support import consumed, setup
from test_shared_billing import billed as billed

from milo_home.activity_billing import ActivityBilling
from milo_home.activity_billing_models import (
    BillingRegistration,
    BillingSnapshot,
    credential_digest,
)
from milo_home.activity_billing_store import BillingStore
from milo_home.activity_billing_store import configuration as activity_configuration
from milo_home.database import Database
from milo_home.errors import ApiError
from milo_home.shared_billing_store import SharedBillingStore


def model_policy(policy, source_models):
    body = policy.model_dump(mode="json")
    for source, models in zip(body["sources"], source_models, strict=True):
        source["allowed_models"] = models
    return policy.model_validate(body)


def test_each_source_and_mixed_history_use_their_own_explicit_whitelist(billed):
    database, now, money, policy, state, _ = billed
    updated = model_policy(policy, [["gpt-6.2-sol", "gpt-6.2-astra"], ["gpt-6.2-astra"]])
    SharedBillingStore(database).configure(updated, 1, now[0])
    state[policy.sources[0].key].update(consumed(now[0], 12))
    state[policy.sources[0].key]["models"] = ["gpt-6.2-sol", "gpt-6.2-astra"]
    state[policy.sources[1].key].update(consumed(now[0], 34, model="gpt-6.2-astra"))
    money.prepare("synthetic-two", "gpt-6.2-astra")
    assert SharedBillingStore(database).summary(now[0])["observed_quota"] == 46
    with pytest.raises(ApiError, match="shared_billing_unavailable"):
        money.prepare("synthetic-two", "gpt-6.2-sol")
    state[policy.sources[0].key]["models"].append("unregistered-model")
    with pytest.raises(ApiError, match="shared_billing_unavailable"):
        money.prepare("synthetic-two", "gpt-6.2-astra")


@pytest.mark.parametrize("models", [[], ["*"], ["gpt-6.?"], ["model", "model"]])
def test_model_scope_rejects_missing_wildcard_or_duplicate_identities(billed, models):
    policy = billed[3]
    with pytest.raises(ValueError):
        model_policy(policy, [models, ["gpt-6.2-sol"]])


@pytest.fixture
def legacy(tmp_path):
    database = Database(tmp_path / "legacy.sqlite3")
    database.initialize()
    now = [1796000000]
    policy = BillingRegistration(
        version=1,
        source_id=uuid4(),
        token_id=200,
        key_sha256=credential_digest("synthetic-one"),
        reader=Path("/synthetic/legacy-reader"),
        activity_profile=Path("/synthetic/activity.toml"),
        native_profile=Path("/synthetic/native.toml"),
        quota_per_usd=500000,
        monthly_limit_quota=50000000,
    )
    BillingStore(database).configure(policy, 0, now[0])
    return database, now, policy


def test_shared_scope_also_controls_original_activity_observer_and_bridge(legacy):
    database, now, legacy_policy = legacy
    money, policy, state, reader = setup(database, lambda: now[0], legacy=legacy_policy)
    updated = model_policy(policy, [["gpt-6.2-sol", "gpt-6.2-astra"], ["gpt-6.2-astra"]])
    SharedBillingStore(database).configure(updated, 1, now[0])
    state[policy.sources[0].key].update(consumed(now[0], 12))
    state[policy.sources[0].key]["models"] = ["gpt-6.2-sol", "gpt-6.2-astra"]
    state[policy.sources[1].key].update(consumed(now[0], 34, model="gpt-6.2-astra"))
    with database.snapshot() as connection:
        row = activity_configuration(connection)
    runtime = SimpleNamespace(
        database=database,
        clock=lambda: now[0],
        native_policy=SimpleNamespace(model="gpt-6.2-sol"),
    )
    activity = ActivityBilling(runtime, row, reader=lambda _: reader(policy.sources[0]))
    activity.prepare("synthetic-one")
    money.prepare("synthetic-two", "gpt-6.2-astra")
    assert BillingStore(database).summary(now[0])["observed_quota"] == 12
    assert SharedBillingStore(database).summary(now[0])["observed_quota"] == 46


def test_without_shared_registration_original_activity_still_requires_its_model(legacy):
    database, now, policy = legacy
    data = dict(
        version=1,
        source_id=str(policy.source_id),
        token_id=policy.token_id,
        key_sha256=policy.key_sha256,
        observed_at=now[0],
        enabled=True,
        expires_at=-1,
        unlimited=False,
        available_quota=1000,
        quota_per_usd=policy.quota_per_usd,
    ) | consumed(now[0], 12)
    data["models"] = ["gpt-6.2-sol", "gpt-6.2-astra"]
    with database.snapshot() as connection:
        row = activity_configuration(connection)
    runtime = SimpleNamespace(
        database=database,
        clock=lambda: now[0],
        native_policy=SimpleNamespace(model="gpt-6.2-sol"),
    )
    activity = ActivityBilling(runtime, row, reader=lambda _: BillingSnapshot.model_validate(data))
    with pytest.raises(ApiError, match="activity_billing_unavailable"):
        activity.prepare("synthetic-one")
