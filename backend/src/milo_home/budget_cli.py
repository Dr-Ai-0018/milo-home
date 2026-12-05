"""Explicit shared budget registration and zero-model authoritative diagnosis."""

import json
import time
from pathlib import Path

from .shared_billing import SharedBilling
from .shared_billing_models import SharedBillingRegistration
from .shared_billing_store import SharedBillingStore


def add_commands(commands):
    budget = commands.add_parser("budget", help="共同月度金额门：登记、保留状态和权威核账")
    actions = budget.add_subparsers(dest="shared_budget_action", required=True)
    configure = actions.add_parser("configure", help="显式登记全部权威令牌，不启用服务或调用模型")
    configure.add_argument("--file", type=Path, required=True)
    configure.add_argument("--expected-revision", type=int, required=True)
    actions.add_parser("status", help="只读显示保留月账，须同时看观察时间")
    check = actions.add_parser("check", help="核全部权威账和指定凭据身份，不调用模型")
    check.add_argument("--credential-file", type=Path, required=True)
    check.add_argument("--model", required=True)


def handle(database, args):
    store = SharedBillingStore(database)
    if args.shared_budget_action == "configure":
        policy = SharedBillingRegistration.model_validate_json(args.file.read_bytes())
        result = store.configure(policy, args.expected_revision, int(time.time()))
    else:
        if args.shared_budget_action == "check":
            from .codex_config import private_read

            credential = private_read(args.credential_file).decode().strip()
            if not credential or any(item in credential for item in "\r\n\x00"):
                raise ValueError("Invalid billing credential file")
            billing = SharedBilling(database)
            billing.prepare(credential, args.model)
            if billing.row is None:
                raise ValueError("Shared billing is not registered")
        result = store.summary(int(time.time()))
    print(json.dumps(result, ensure_ascii=False))
