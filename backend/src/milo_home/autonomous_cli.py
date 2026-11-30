"""Local activity management, with separately confirmed execution and recovery."""

import argparse
import json
from pathlib import Path
from uuid import UUID

from .database import CURRENT_SCHEMA_VERSION


def integer(value):
    number = int(value)
    if not 0 <= number <= 2**63 - 1:
        raise argparse.ArgumentTypeError("必须是非负的64位整数")
    return number


def revision(value):
    number = integer(value)
    if number == 0:
        raise argparse.ArgumentTypeError("修订版本必须大于零")
    return number


def add_commands(commands):
    group = commands.add_parser("activity", help="自主活动政策、安排及显式单轮执行")
    actions = group.add_subparsers(dest="activity_action", required=True)
    budget = actions.add_parser("budget", help="登记专用月度金额门；不启用服务或调用模型")
    budgets = budget.add_subparsers(dest="budget_action", required=True)
    budgets.add_parser("status", help="查看保留的月账观察，不冒充最新账单")
    budget_configure = budgets.add_parser("configure")
    budget_configure.add_argument("--file", type=Path, required=True)
    budget_configure.add_argument("--expected-revision", type=integer, required=True)
    budget_check = budgets.add_parser("check", help="权威读账并核原绑定，零模型调用")
    budget_check.add_argument("--native-home", type=Path, required=True)
    budget_check.add_argument("--credential-file", type=Path, required=True)
    access = actions.add_parser("access", help="独立授予或撤销活动账号资格，不改变交办权")
    grants = access.add_subparsers(dest="access_action", required=True)
    for name in ("grant", "revoke"):
        grants.add_parser(name).add_argument("--user", type=UUID, required=True)
    policy = actions.add_parser("policy", help="默认关闭的范围及公开政策")
    policies = policy.add_subparsers(dest="policy_action", required=True)
    policies.add_parser("show")
    configure = policies.add_parser("configure", help="替换政策；取消旧待执行来源，保留已领取事实")
    configure.add_argument("--file", type=Path, required=True)
    configure.add_argument("--expected-revision", type=integer, required=True, help="首次配置用0")
    configure.add_argument(
        "--first-opportunity", type=UUID, help="从关闭转为启用时明确首个自由机会"
    )
    configure.add_argument("--due-at", type=integer, help="首个机会Unix秒，必须与身份一起提供")
    configure.add_argument(
        "--confirm-public", action="store_true", help="明确授权政策中的有限公开范围"
    )
    for name in ("create", "revise", "show"):
        action = actions.add_parser(name, help="管理实际想做的事，不创建访客订单")
        action.add_argument("--id", type=UUID, required=True)
        if name != "show":
            action.add_argument("--file", type=Path, required=True)
        if name == "revise":
            action.add_argument("--expected-revision", type=revision, required=True)
    opportunity = actions.add_parser("opportunity", help="安排一次明确机会或取消待执行机会")
    opportunities = opportunity.add_subparsers(dest="opportunity_action", required=True)
    for name in ("schedule", "cancel", "show"):
        action = opportunities.add_parser(name)
        action.add_argument("--id", type=UUID, required=True)
        if name == "cancel":
            action.add_argument("--expected-revision", type=revision, required=True)
        elif name == "schedule":
            action.add_argument("--due-at", type=integer, required=True)
            action.add_argument("--policy-revision", type=revision, required=True)
            action.add_argument("--activity-id", type=UUID)
            action.add_argument("--activity-revision", type=revision)
    for name in ("run", "take-next"):
        run = actions.add_parser(name, help="沿原主对话至多执行一个真实机会，可能产生费用")
        if name == "run":
            run.add_argument("--opportunity", type=UUID, required=True)
        run.add_argument("--native-home", type=Path, required=True)
        run.add_argument("--profile", type=Path)
        run.add_argument("--credential-file", type=Path)
        run.add_argument("--timeout", type=int, default=3600, help="1–3600秒，准备和执行共用")
        run.add_argument("--execute", action="store_true", required=True)
    recovery = actions.add_parser("recover", help="只停止核对原执行并补保存，不发送原生请求")
    recovery.add_argument("--attempt", type=UUID, required=True)
    recovery.add_argument("--native-home", type=Path, required=True)
    recovery.add_argument("--confirm-stop", action="store_true", required=True)
    service = actions.add_parser("service", help="独立活动服务登记、停用及明确恢复；不安装timer")
    services = service.add_subparsers(dest="service_action", required=True)
    for name in ("register", "status", "disable", "resume"):
        command = services.add_parser(name)
        if name == "register":
            command.add_argument("--native-home", type=Path, required=True)
            command.add_argument("--timer-unit", required=True)
            command.add_argument("--enable", action="store_true")


def local_show(database, args):
    from .autonomous_storage import activity_row, missing, opportunity_view

    with database.connect() as connection:
        if args.activity_action == "show":
            row = activity_row(connection, str(args.id))
            return {key: value for key, value in dict(row).items() if key != "sequence"}
        row = connection.execute(
            "SELECT * FROM autonomous_opportunities WHERE id=?", (str(args.id),)
        ).fetchone()
        if row is None:
            raise missing()
        return opportunity_view(row)


def handle(database, args):
    from .autonomous_inputs import (
        AutonomousActivityInput,
        AutonomousFirstOpportunity,
        AutonomousPolicyInput,
    )
    from .autonomous_policy import AutonomousPolicy
    from .autonomous_sources import AutonomousSources

    with database.connect() as connection:
        if connection.execute("PRAGMA user_version").fetchone()[0] != CURRENT_SCHEMA_VERSION:
            raise ValueError("Activity management requires the current schema; it does not migrate")
    if args.activity_action == "budget":
        from .activity_billing_cli import handle

        handle(database, args)
        return
    if args.activity_action == "service":
        service_command(database, args)
        return
    if args.activity_action in {"run", "recover", "take-next"}:
        from .autonomous_execution_cli import execute

        result = execute(database, args)
        print(json.dumps(result, ensure_ascii=False))
        if result["outcome"] in {"failed", "timed_out", "needs_reconciliation"}:
            raise SystemExit(1)
        return
    policy, sources = AutonomousPolicy(database), AutonomousSources(database)
    action = args.activity_action
    if action == "access":
        result = policy.set_access(str(args.user), args.access_action == "grant")
    elif action == "policy":
        if args.policy_action == "show":
            result = policy.show()
        else:
            content = AutonomousPolicyInput.model_validate_json(
                args.file.read_text(encoding="utf-8")
            )
            if content.publication.mode == "publish_authorized" and not args.confirm_public:
                raise ValueError("Public capability requires explicit confirmation")
            if (args.first_opportunity is None) != (args.due_at is None):
                raise ValueError("First opportunity requires both identity and time")
            first = (
                AutonomousFirstOpportunity(id=args.first_opportunity, due_at=args.due_at)
                if args.first_opportunity
                else None
            )
            result = policy.configure(content, args.expected_revision, first=first)
    elif action in {"create", "revise"}:
        content = AutonomousActivityInput.model_validate_json(args.file.read_text(encoding="utf-8"))
        result = (
            sources.create(str(args.id), content)
            if action == "create"
            else sources.revise(str(args.id), content, args.expected_revision)
        )
    elif action == "show" or args.opportunity_action == "show":
        result = local_show(database, args)
    elif args.opportunity_action == "cancel":
        result = sources.cancel(str(args.id), args.expected_revision)
    else:
        result = sources.schedule(
            str(args.id),
            args.due_at,
            args.policy_revision,
            activity_id=str(args.activity_id) if args.activity_id else None,
            activity_revision=args.activity_revision,
        )
    print(json.dumps(result, ensure_ascii=False))


def service_command(database, args):
    from .autonomous_services import AutonomousServices, service_row
    from .codex_journal import PrivateJournal
    from .work_runtime import WorkRuntime

    store = AutonomousServices(database)
    if args.service_action == "register":
        runtime = WorkRuntime(database, PrivateJournal(args.native_home, initialize=False))
        store.configure(runtime, args.timer_unit, enabled=args.enable)
    elif args.service_action == "disable":
        store.disable()
    elif args.service_action == "resume":
        store.resume()
    with database.snapshot() as connection:
        row = service_row(connection)
        result = {"registered": row is not None, "automatic_execution_requested": False}
        if row:
            result.update(
                enabled=bool(row["enabled"]),
                revision=row["revision"],
                fault=row["fault_code"],
                checked_at=row["checked_at"],
            )
    print(json.dumps(result))
