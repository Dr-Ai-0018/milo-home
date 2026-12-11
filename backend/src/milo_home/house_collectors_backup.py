"""Read current backup classes without importing or initializing backup machinery."""

import hashlib
import re
import subprocess

from .house_collectors import integer, observation, systemd_properties, timestamp
from .house_source_files import json_object, read_bytes, read_json

TROUBLED = {"failed", "blocked", "needs_reconciliation", "retry_exhausted", "verification_pending"}
KNOWN_STATUSES = TROUBLED | {"running", "deferred", "verified", "never_verified"}
BACKUP_CLASSES = ("db-core", "app-files", "milo-paired", "host-files")


def backup_policies(content):
    config = json_object(content)
    if type(config.get("version")) is not int or config["version"] != 1:
        raise ValueError("Unsupported backup configuration")
    classes = config.get("classes")
    if not isinstance(classes, dict) or set(classes) != set(BACKUP_CLASSES):
        raise ValueError("Current backup classes are unavailable")
    policies = {}
    for name, policy in classes.items():
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,55}", name) or not isinstance(policy, dict):
            raise ValueError("Invalid backup class")
        interval = integer(policy.get("interval_seconds"), minimum=1)
        stale = integer(policy.get("stale_seconds"), minimum=interval)
        warn = policy.get("warn_when_due", False)
        if type(warn) is not bool:
            raise ValueError("Invalid backup warning policy")
        policies[name] = (interval, stale, warn)
    return hashlib.sha256(content).hexdigest(), policies


def observer_state(properties, *, now, max_age_seconds):
    if properties.get("LoadState") != "loaded":
        return "unknown", {}
    try:
        start = timestamp(properties.get("ExecMainStartTimestamp"))
        finish = timestamp(properties.get("ExecMainExitTimestamp"))
    except (TypeError, ValueError):
        return "unknown", {}
    if not 0 < start <= finish <= now or now - finish > max_age_seconds:
        return "unknown", {}
    metrics = {"observer_age_seconds": now - finish}
    if properties.get("ActiveState") not in {"inactive", "failed"}:
        return "unknown", metrics
    if properties.get("Result") == "success" and properties.get("ExecMainStatus") == "0":
        return "normal", metrics
    if properties.get("Result") not in {None, "", "success"} or properties.get(
        "ExecMainStatus"
    ) not in {None, "", "0"}:
        return "attention", metrics
    return "unknown", metrics


def evaluate_backup(source, config_bytes, state, properties, *, now):
    integer(now)
    digest, policies = backup_policies(config_bytes)
    if type(state.get("version")) is not int or state["version"] != 1:
        raise ValueError("Unsupported backup state")
    entries = state.get("classes")
    if not isinstance(entries, dict):
        raise ValueError("Backup classes are unavailable")
    monitor, monitor_metrics = observer_state(
        properties, now=now, max_age_seconds=source.max_age_seconds
    )
    observations = [
        observation(
            source,
            "backup-observer",
            monitor,
            {
                "normal": "备份健康观察正常",
                "attention": "备份健康检查未通过",
                "unknown": "备份健康观察不可用",
            }[monitor],
            now=now,
            metrics=monitor_metrics,
        )
    ]
    for name, (interval, stale, warn) in policies.items():
        entry = entries.get(name, {})
        state_name, summary = "unknown", "备份类别缺少有效观察"
        metrics = {}
        if isinstance(entry, dict):
            stamp = entry.get("last_verified_at")
            status = entry.get("status", "never_verified")
            matching = entry.get("last_config_sha256") == digest
            pending = entry.get("execution_failure_pending", False)
            if type(pending) is not bool:
                pending = True
            if status in KNOWN_STATUSES and type(stamp) is int and 0 < stamp <= now and matching:
                age = now - stamp
                metrics = {
                    "verified_age_seconds": age,
                    "stale_seconds": stale,
                }
                if monitor == "unknown":
                    summary = "备份健康观察过期或不可用"
                elif age > stale or status in TROUBLED or pending:
                    state_name, summary = "attention", "备份过期、失败或尚待核对"
                elif warn and age >= interval:
                    state_name, summary = "attention", "备份已到期，等待本轮验证"
                else:
                    state_name, summary = "normal", "备份验证有效"
            elif status in TROUBLED and matching and monitor != "unknown":
                state_name, summary = "attention", "备份失败或尚待核对"
        observations.append(
            observation(source, "backup-" + name, state_name, summary, now=now, metrics=metrics)
        )
    return observations


def collect_backup(source, *, now, unit_runner=systemd_properties):
    if source.observation_file is not None:
        from .house_backup_observation import collect_observation

        return collect_observation(source, now=now)
    try:
        return evaluate_backup(
            source,
            read_bytes(source.config_file),
            read_json(source.state_file),
            unit_runner(source.health_unit),
            now=now,
        )
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        return [
            observation(source, condition, "unknown", "备份来源不可用或格式无效", now=now)
            for condition in ("backup-observer", *("backup-" + name for name in BACKUP_CLASSES))
        ]
