"""Explicit local audit commands; never migrate, execute, or send a message."""

import json
from pathlib import Path
from uuid import UUID

from .codex_config import private_read
from .house_operations import HouseOperations
from .house_operations_models import OperationRecord


def add_commands(commands):
    command = commands.add_parser("house-ops", help="原报警运行的动手前后记录，不执行运维动作")
    actions = command.add_subparsers(dest="house_ops_action", required=True)
    record = actions.add_parser("record", help="沿原run/event持久保存一条脱敏操作记录")
    record.add_argument("--run", type=UUID, required=True)
    record.add_argument("--file", type=Path, required=True)
    history = actions.add_parser("history", help="只读查看本人固定运维提醒中的记录")
    history.add_argument("--owner", type=UUID, required=True)
    history.add_argument("--conversation", type=UUID, required=True)
    history.add_argument("--before", type=int)


def handle(database, args):
    store = HouseOperations(database)
    if args.house_ops_action == "record":
        record = OperationRecord.model_validate_json(private_read(args.file, limit=16384))
        result = store.record(args.run, record)
    else:
        result = store.history(str(args.owner), str(args.conversation), before=args.before)
    print(json.dumps(result, ensure_ascii=False))
