"""Trusted operational instructions and a locally generated audit command."""

import pwd
import sys


def record_context(database_path, run_id):
    metadata = database_path.stat()
    account = pwd.getpwuid(metadata.st_uid)
    command = [sys.executable, "-m", "milo_home.cli", "--database", str(database_path)]
    if account.pw_uid != 0:
        command.extend(["--database-user", account.pw_name])
    return {
        "record_command": [*command, "house-ops", "record", "--run", run_id, "--file"],
        "local_record_command": [
            *command,
            "house-ops",
            "local-record",
            "--run",
            run_id,
            "--database-device",
            str(metadata.st_dev),
            "--database-inode",
            str(metadata.st_ino),
        ],
        "local_record_arguments": [
            "--file",
            "private_record_json",
            "--out",
            "new_private_log_file",
        ],
        "import_log_command": [*command, "house-ops", "import-log", "--file"],
        "record_file": "new_private_json_file",
        "schema": "OperationRecord v1",
        "phases": ["before", "after", "waiting", "note"],
        "outcomes": {
            "before": ["planned"],
            "after": ["succeeded", "failed", "unknown"],
            "waiting": ["waiting"],
            "note": ["no_action"],
        },
        "fields": [
            "version",
            "action_id",
            "event_id",
            "phase",
            "action",
            "target",
            "summary",
            "evidence",
            "authorization",
            "rollback",
            "outcome",
        ],
        "actions": ["observe", "restart", "isolate", "cleanup", "other"],
        "target_fields": ["kind", "name", "identity"],
        "target_kinds": ["unit", "container", "process", "path", "host"],
    }


RULES = (
    "动手前用operations.record_command加私有JSON文件路径保存before，须拿到持久回执才执行。"
    "action_id用新UUID，event_id取本轮；同一动作after沿原action_id、action和target，"
    "分别填现场证据、授权依据、回退和真实结果，不写密钥、完整私信或私有请求。"
    "target必须是核过的精确对象：unit全名/容器ID/进程PID+starttime+cgroup/文件设备与inode；"
    "名字与identity都要写。重启按同incident和对象最多一次，失败或未知也不返还次数。"
    "无需动作写observe/note/no_action；等待程林决定写waiting，不能把等待写成已做。"
    "记录入口不授予新权限；若本站故障，只在确需立即止损且符合原约定时先写私有本机前置日志，"
    "用operations.local_record_command加local_record_arguments保存；拿到saved后才继续，"
    "恢复后用import_log_command导入原日志，不回填假成功或重做动作。"
    "本机日志只记录，不授予动作许可；不能核清重启历史时也不要再重启。"
    "连本机证据也留不下就停止动作。"
    "完整保护名单：ai-api、ai-cpa、ai-cpa-manager-plus、ai-subapi、ai-codex-proxy、ai-cx-switch、"
    "ai-aidraw、ai-postgres、ai-redis、prolite-ledger、group-rate-monitor-*、gpufleet、playwright-mcp；"
    "honeypot-*、20x-capture、honeypot-collector、honeypot-loopback-proxy；"
    "milo-home-*、milo-house-*、awz-pages*、ai-partner、stage-a、radar-admin、claudeq-*、local-proxy、"
    "sing-box、frps、登记的bridge/隧道、nginx、docker/containerd、fail2ban、atop；"
    "awz-backup-v2*、milo-disk-guard、cpa-request-log-retention。未知归属默认保护。"
    "保护对象不能停用或删除；可恢复且无他人影响的单对象故障才可按约定重启一次。"
    "nginx、docker/containerd、数据库、网关或隧道影响别人时先等决定。"
    "删除有用数据/备份/快照/证据/配置/源码，关闭入口、整机重启、IP黑名单、DNS/证书、"
    "计费/限额、非泄露凭据/用户、购买资源、对外消息与发布仍先问程林。"
    "蜜罐内部攻击流量是预期数据；合法备份/构建不视为异常进程，不能拿CPU报警线覆盖备份守卫。"
)
