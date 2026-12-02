"""Explicit bounded transport policy and dependency-health inspection."""

import json
from pathlib import Path
from uuid import UUID

from .codex_config import NewawzConfig
from .codex_journal import PrivateJournal
from .execution_control import execution_busy
from .execution_lock import execution_lock
from .native_network_policy import configure, dependency_key
from .work_runtime import WorkRuntime


def add_commands(commands):
    parser = commands.add_parser("network-policy", help="登记有限网络重试、查看或明确恢复依赖健康")
    actions = parser.add_subparsers(dest="network_action", required=True)
    for name in ("show", "configure", "reset-health"):
        action = actions.add_parser(name)
        action.add_argument("--owner", type=UUID, required=True)
        action.add_argument("--native-home", type=Path, required=True)
        if name == "configure":
            action.add_argument("--expected-revision", type=int, required=True)
            action.add_argument("--request-retries", type=int, choices=range(4), default=2)
            action.add_argument("--stream-retries", type=int, choices=range(3), default=1)
            action.add_argument("--automatic-replies", action="store_true")
        if name == "reset-health":
            action.add_argument("--profile", type=Path)


def handle(database, args):
    owner = str(args.owner)
    journal = PrivateJournal(
        args.native_home, initialize=False, read_only=args.network_action == "show"
    )
    runtime = WorkRuntime(database, journal)
    linked = journal.business_binding()
    if linked is None or linked.owner_id != owner:
        raise ValueError("Network policy requires the original owner")
    if args.network_action == "configure":
        policy = configure(
            runtime,
            owner,
            args.expected_revision,
            args.request_retries,
            args.stream_retries,
            args.automatic_replies,
        )
    else:
        policy = runtime.network_policy
        with execution_lock(database) as lease:
            runtime.check_session_binding(owner, linked.session_id, lease=lease)
            if args.network_action == "reset-health":
                key = dependency_key(runtime, NewawzConfig.load(args.profile))
                with database.connect(write=True) as connection:
                    if execution_busy(connection):
                        raise ValueError("Reconcile original occupancy before resetting health")
                    now = int(runtime.clock())
                    row = connection.execute(
                        "SELECT updated_at FROM execution_dependency_health WHERE dependency=?",
                        (key,),
                    ).fetchone()
                    if row and row[0] > now:
                        raise ValueError("Health clock moved backwards")
                    connection.execute(
                        "UPDATE execution_dependency_health SET consecutive_failures=0,"
                        "cooldown_until=0,blocked_reason=NULL,updated_at=? WHERE dependency=?",
                        (now, key),
                    )
    with database.snapshot() as connection:
        health = [
            dict(row)
            for row in connection.execute(
                "SELECT dependency,consecutive_failures,cooldown_until,blocked_reason,updated_at "
                "FROM execution_dependency_health WHERE owner_id=? ORDER BY dependency",
                (owner,),
            )
        ]
    print(
        json.dumps(
            {
                "registered": policy is not None,
                "policy": policy.summary() if policy else None,
                "dependencies": health,
                "automatic_execution_requested": False,
            }
        )
    )
