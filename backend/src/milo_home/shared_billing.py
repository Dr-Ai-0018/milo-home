"""A shared gate reads every registered token without altering native profiles or keys."""

import time

from .activity_billing_models import credential_digest
from .activity_billing_reader import read_snapshot
from .errors import ApiError
from .shared_billing_configuration import configuration, registration
from .shared_billing_permits import check_available, unavailable
from .shared_billing_store import SharedBillingStore


class SharedBilling:
    def __init__(self, database, clock=time.time, *, reader=None):
        self.database = database
        self.clock = clock
        self.reader = reader or read_snapshot
        self.row = None
        self.source_key = None
        self.observation_id = None
        self.credential = None
        self.model = None

    def prepare(self, credential, model):
        self.credential = credential
        self.model = model
        self.row = None
        self.source_key = None
        self.observation_id = None
        with self.database.snapshot() as connection:
            row = configuration(connection)
        if row is None:
            return
        policy = registration(row)
        digest = credential_digest(credential)
        source = next((item for item in policy.sources if item.key_sha256 == digest), None)
        if not policy.enabled or source is None or model not in source.allowed_models:
            raise unavailable()
        try:
            snapshots = [self.reader(item) for item in policy.sources]
            observation_id = SharedBillingStore(self.database).observe(
                row, snapshots, int(self.clock()), model
            )
        except (ApiError, ValueError, OSError):
            raise unavailable() from None
        self.row = dict(row)
        self.source_key = source.key
        self.observation_id = observation_id
        self.check()

    def refresh(self):
        if self.credential is None or self.model is None:
            raise unavailable()
        self.prepare(self.credential, self.model)

    def refresh_admission(self, kind, execution_id):
        """Read fresh authority for one original reservation without changing its identity."""
        with self.database.snapshot() as connection:
            row = configuration(connection)
            if row is None and self.row is None:
                return
            if self.row is None or dict(row or {}) != self.row:
                raise unavailable()
            permit = connection.execute(
                "SELECT source_key,authorized_at,reconciled_by FROM shared_billing_admissions "
                "WHERE kind=? AND execution_id=?",
                (kind, execution_id),
            ).fetchone()
            if (
                permit is None
                or permit["source_key"] != self.source_key
                or permit["authorized_at"] is not None
                or permit["reconciled_by"] is not None
            ):
                raise unavailable()
        try:
            policy = registration(self.row)
            snapshots = [self.reader(source) for source in policy.sources]
            observation_id = SharedBillingStore(self.database).observe(
                self.row, snapshots, int(self.clock()), self.model
            )
        except (ApiError, OSError, ValueError):
            raise unavailable() from None
        with self.database.snapshot() as connection:
            check_available(
                connection,
                self.row,
                observation_id,
                int(self.clock()),
                own_shared=(kind, execution_id),
                activity_attempt_id=execution_id if kind == "activity" else None,
            )
        self.observation_id = observation_id

    def check(self):
        with self.database.snapshot() as connection:
            current = configuration(connection)
            if current is None and self.row is None:
                return
            if self.row is None or self.observation_id is None:
                raise unavailable()
            check_available(connection, self.row, self.observation_id, int(self.clock()))
