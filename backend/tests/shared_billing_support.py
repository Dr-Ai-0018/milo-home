"""Synthetic authoritative token observations; never contacts a gateway."""

from pathlib import Path
from uuid import uuid4

from milo_home.activity_billing_models import BillingSnapshot, credential_digest, month_at
from milo_home.shared_billing import SharedBilling
from milo_home.shared_billing_models import BillingSource, SharedBillingRegistration
from milo_home.shared_billing_store import SharedBillingStore


def migrate(database):
    with database.connect(write=True) as connection:
        if (
            connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name='shared_billing_policy'"
            ).fetchone()
            is None
        ):
            path = Path(__file__).parents[1] / "src/milo_home/migrations/044_shared_billing.sql"
            connection.executescript(path.read_text())


def setup(database, clock, *, credential="synthetic-one", model="gpt-6.2-sol", legacy=None):
    migrate(database)
    source = BillingSource(
        source_id=legacy.source_id if legacy else uuid4(),
        token_id=legacy.token_id if legacy else 200,
        key_sha256=legacy.key_sha256 if legacy else credential_digest(credential),
        reader=Path("/synthetic/reader-one"),
        allowed_models=[model],
    )
    other = BillingSource(
        source_id=uuid4(),
        token_id=201,
        key_sha256=credential_digest("synthetic-two"),
        reader=Path("/synthetic/reader-two"),
        allowed_models=[model],
    )
    policy = SharedBillingRegistration(
        version=1,
        sources=[source, other],
        quota_per_usd=500000,
        monthly_limit_quota=50000000,
    )
    state = {source.key: {}, other.key: {}}

    def reader(selected):
        body = dict(
            version=1,
            source_id=str(selected.source_id),
            token_id=selected.token_id,
            key_sha256=selected.key_sha256,
            observed_at=int(clock()),
            enabled=True,
            expires_at=-1,
            unlimited=False,
            available_quota=75000000,
            used_quota=0,
            quota_per_usd=500000,
            months=[],
            models=[],
        )
        body.update(state[selected.key])
        return BillingSnapshot.model_validate(body)

    SharedBillingStore(database).configure(policy, 0, int(clock()))
    money = SharedBilling(database, clock, reader=reader)
    return money, policy, state, reader


def consumed(now, quota, *, model="gpt-6.2-sol", month=None, count=1):
    return dict(
        used_quota=quota,
        months=[
            dict(
                month=month or month_at(now),
                quota=quota,
                log_count=count,
                max_log_id=count,
            )
        ],
        models=[model],
    )


def run(database, now):
    user, thread, identity = str(uuid4()), str(uuid4()), str(uuid4())
    with database.connect(write=True) as connection:
        connection.execute(
            "INSERT INTO users VALUES (?,?,?,?,?)", (user, user, "合成", "hash", now)
        )
        connection.execute("INSERT INTO threads VALUES (?,?,?)", (thread, user, now))
        connection.execute(
            "INSERT INTO runs(id,thread_id,status,created_at,deadline_at,unit_name) "
            "VALUES (?,?,'queued',?,?,?)",
            (identity, thread, now, now + 3600, "milo-reply-" + identity),
        )
    return identity
