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
    local = actions.add_parser("local-record", help="本站不可写时仅保存私有本机日志，不打开业务库")
    local.add_argument("--run", type=UUID, required=True)
    local.add_argument("--file", type=Path, required=True)
    local.add_argument("--database-device", type=int, required=True)
    local.add_argument("--database-inode", type=int, required=True)
    local.add_argument("--out", type=Path, required=True)
    recover = actions.add_parser("import-log", help="沿原ID补录本机日志，不重做动作")
    recover.add_argument("--file", type=Path, required=True)
    history = actions.add_parser("history", help="只读查看本人固定运维提醒中的记录")
    history.add_argument("--owner", type=UUID, required=True)
    history.add_argument("--conversation", type=UUID, required=True)
    history.add_argument("--before", type=int)


def handle(database, args):
    store = HouseOperations(database)
    if args.house_ops_action == "record":
        record = OperationRecord.model_validate_json(private_read(args.file, limit=16384))
        result = store.record(args.run, record)
    elif args.house_ops_action == "import-log":
        from .house_operations_log import import_local

        result = import_local(store, args.file)
    else:
        result = store.history(str(args.owner), str(args.conversation), before=args.before)
    print(json.dumps(result, ensure_ascii=False))


def local_record(args):
    from .config import Settings
    from .house_operations_log import save_local

    record = OperationRecord.model_validate_json(private_read(args.file, limit=16384))
    result = save_local(
        Settings.from_env().database,
        args.database_device,
        args.database_inode,
        args.run,
        record,
        args.out,
    )
    print(json.dumps(result, ensure_ascii=False))
