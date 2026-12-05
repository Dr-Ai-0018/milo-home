"""Explicit local registration and credential files; never implicitly migrate or execute."""

import json
import secrets
from pathlib import Path
from uuid import UUID

from .codex_config import private_create, private_read
from .house_alert_models import AlertPolicy
from .house_alert_store import HouseAlertStore, require_registration
from .house_observations import Observation


def add_commands(commands):
    command = commands.add_parser("house-alert", help="受限值守身份与固定运维提醒，不自动启用")
    actions = command.add_subparsers(dest="house_alert_action", required=True)
    credential = actions.add_parser("credential", help="生成新值守凭据，仅写私有新文件")
    credential.add_argument("--out", type=Path, required=True)
    register = actions.add_parser("configure", help="显式登记身份、固定会话与观察白名单")
    register.add_argument("--file", type=Path, required=True)
    register.add_argument("--credential-file", type=Path, required=True)
    register.add_argument("--expected-revision", type=int, required=True)
    actions.add_parser("status", help="只读核对登记，不显示凭据或私信")
    receive = actions.add_parser("receive", help="按原身份与幂等键投递一份结构化观察")
    receive.add_argument("--file", type=Path, required=True)
    receive.add_argument("--credential-file", type=Path, required=True)
    receive.add_argument("--id", type=UUID, required=True)


def handle(database, args):
    store = HouseAlertStore(database)
    if args.house_alert_action == "status":
        with database.snapshot() as connection:
            from .house_alert_store import configuration

            row = configuration(connection)
            if row is None:
                result = {"configured": False}
            else:
                row, policy = require_registration(database, connection)
                result = {
                    "configured": True,
                    "revision": row["revision"],
                    "conversation_id": row["conversation_id"],
                    "enabled": policy.enabled,
                    "wake_enabled": policy.wake_enabled,
                }
    else:
        credential = private_read(args.credential_file, limit=256).decode().strip()
        if args.house_alert_action == "configure":
            policy = AlertPolicy.model_validate_json(private_read(args.file, limit=32768))
            result = store.configure(policy, credential, args.expected_revision)
        else:
            observation = Observation.model_validate_json(private_read(args.file, limit=8192))
            result, _ = store.receive(credential, args.id, observation)
    print(json.dumps(result, ensure_ascii=False))


def create_credential(path):
    private_create(path, (secrets.token_urlsafe(48) + "\n").encode())
    print("Machine credential saved to the new private file.")
