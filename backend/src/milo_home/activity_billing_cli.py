"""Explicit registration and read-only diagnosis; never enables an activity service."""

import json
import time

from .activity_billing import configured_activity_runtime
from .activity_billing_models import BillingRegistration
from .activity_billing_store import BillingStore, configuration, registration
from .work_credentials import load_credential


def handle(database, args):
    store = BillingStore(database)
    if args.budget_action == "configure":
        policy = BillingRegistration.model_validate_json(args.file.read_bytes())
        result = store.configure(policy, args.expected_revision, int(time.time()))
    else:
        if args.budget_action == "check":
            with database.snapshot() as connection:
                row = configuration(connection)
            if row is None:
                raise ValueError("Activity billing is not registered")
            args.profile = registration(row).activity_profile
            config, _, billing = configured_activity_runtime(database, args)
            billing.prepare(load_credential(config, args.credential_file))
        result = store.summary(int(time.time()))
    print(json.dumps(result, ensure_ascii=False))
