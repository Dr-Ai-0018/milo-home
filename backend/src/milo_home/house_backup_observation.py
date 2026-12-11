"""Translate AWZ's authoritative summary without reimplementing its scope fingerprints."""

from .house_collectors import integer, observation
from .house_collectors_backup import BACKUP_CLASSES, KNOWN_STATUSES, TROUBLED, backup_policies
from .house_source_files import read_bytes, read_json

CHECK_AGES = {
    "repository": 2 * 86400,
    "repository_data": 2 * 86400,
    "postgres_restore": 8 * 86400,
    "milo_restore": 8 * 86400,
}
CONDITIONS = (
    "backup-observer",
    *("backup-" + name for name in BACKUP_CLASSES),
    *("backup-" + name.replace("_", "-") for name in CHECK_AGES),
    "backup-retired-pending",
)


def document_shape(document):
    if type(document.get("schema")) is not int or document["schema"] != 1:
        raise ValueError("Unsupported backup observation schema")
    if type(document.get("healthy")) is not bool:
        raise ValueError("Missing authoritative backup health")
    classes, checks, retired = (
        document.get(key) for key in ("classes", "checks", "retired_pending")
    )
    if (
        not isinstance(classes, dict)
        or set(classes) != set(BACKUP_CLASSES)
        or not isinstance(checks, dict)
        or not set(CHECK_AGES).issubset(checks)
        or any(not isinstance(item, dict) for item in (*classes.values(), *checks.values()))
        or not isinstance(retired, dict)
        or any(not isinstance(value, str) for value in retired.values())
    ):
        raise ValueError("Incomplete backup observation")
    return classes, checks, retired


def verified_age(item, observed, now):
    stamp = item.get("last_verified_at")
    if stamp is None:
        return None
    integer(stamp, minimum=1)
    if stamp > observed:
        raise ValueError("Backup verification is later than its observation")
    return now - stamp


def class_state(item, policy, observed, now):
    if (
        type(item.get("fresh")) is not bool
        or item.get("health") not in {"healthy", "attention", "unhealthy"}
        or item.get("status") not in KNOWN_STATUSES
    ):
        raise ValueError("Invalid authoritative backup class")
    interval, stale, warn = policy
    age = verified_age(item, observed, now)
    metrics = {"stale_seconds": stale}
    captured = item.get("last_captured_at")
    if captured is not None:
        integer(captured, minimum=1)
        if age is None or captured > item["last_verified_at"]:
            raise ValueError("Backup capture does not precede its verification")
        metrics["captured_age_seconds"] = now - captured
    if age is not None:
        metrics["verified_age_seconds"] = age
    if item["fresh"] and (captured is None or age is None):
        raise ValueError("Fresh backups require capture and verification times")
    troubled = (
        not item["fresh"]
        or item["health"] != "healthy"
        or item["status"] in TROUBLED
        or captured is None
        or now - captured > stale
        or warn
        and now - captured >= interval
    )
    return ("attention" if troubled else "normal"), metrics


def check_state(item, observed, now, max_age):
    if type(item.get("fresh")) is not bool:
        raise ValueError("Missing backup check freshness")
    status = item.get("last_status")
    if status not in {None, "verified", "failed", "deferred", "running"}:
        raise ValueError("Unknown backup check status")
    age = verified_age(item, observed, now)
    metrics = {}
    if age is not None:
        metrics["verified_age_seconds"] = age
    retry = item.get("next_attempt_at")
    if retry is not None:
        integer(retry, minimum=1)
        metrics["retry_in_seconds"] = max(0, retry - now)
    troubled = (
        not item["fresh"]
        or age is None
        or age > max_age
        or status not in {None, "verified"}
        or retry is not None
    )
    return ("attention" if troubled else "normal"), metrics


def evaluate_observation(source, config_bytes, document, *, now):
    integer(now)
    _, policies = backup_policies(config_bytes)
    classes, checks, retired = document_shape(document)
    observed = integer(document.get("observed_at"), minimum=1)
    if not 0 <= now - observed <= source.max_age_seconds:
        raise ValueError("Backup observation heartbeat expired or moved into the future")
    output = []
    for name in BACKUP_CLASSES:
        state, metrics = class_state(classes[name], policies[name], observed, now)
        output.append(
            observation(
                source,
                "backup-" + name,
                state,
                "备份验证有效" if state == "normal" else "备份到期、失败或尚待核对",
                now=now,
                metrics=metrics,
            )
        )
    for name, max_age in CHECK_AGES.items():
        state, metrics = check_state(checks[name], observed, now, max_age)
        output.append(
            observation(
                source,
                "backup-" + name.replace("_", "-"),
                state,
                "备份检查有效" if state == "normal" else "备份检查失败、过期或等待补跑",
                now=now,
                metrics=metrics,
            )
        )
    output.append(
        observation(
            source,
            "backup-retired-pending",
            "attention" if retired else "normal",
            "退役备份任务尚待核对" if retired else "没有待核对的退役备份任务",
            now=now,
            metrics={"pending_count": len(retired)},
        )
    )
    healthy = document["healthy"] and all(item.state == "normal" for item in output)
    output.insert(
        0,
        observation(
            source,
            "backup-observer",
            "normal" if healthy else "attention",
            "备份健康观察正常" if healthy else "备份健康观察存在待处理事项",
            now=now,
            metrics={"observer_age_seconds": now - observed},
        ),
    )
    return output


def collect_observation(source, *, now):
    try:
        return evaluate_observation(
            source, read_bytes(source.config_file), read_json(source.observation_file), now=now
        )
    except (OSError, ValueError, TypeError, KeyError):
        return [
            observation(source, name, "unknown", "备份观察不可用、过期或格式无效", now=now)
            for name in CONDITIONS
        ]
