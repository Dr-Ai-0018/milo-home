"""Separate disk pressure, attribution failures and observer availability."""

from .house_collectors import finite_number, integer, observation
from .house_source_files import read_json

GIB = 1024**3
LEVELS = {
    "normal": 0,
    "warning": 1,
    "pressure": 2,
    "high": 3,
    "critical": 4,
}
CONDITIONS = ("disk-pressure", "disk-attribution", "disk-observer")


def unavailable_disk(source, *, now):
    return [
        observation(source, condition, "unknown", "磁盘看护来源过期、不可用或格式无效", now=now)
        for condition in CONDITIONS
    ]


def evaluate_disk(source, report, *, now, previous=None):
    integer(now)
    stamp = integer(report.get("recorded_at_unix"))
    if stamp > now or now - stamp > source.max_age_seconds:
        return unavailable_disk(source, now=now)
    percent = finite_number(report.get("used_percent"), maximum=100)
    available = integer(report.get("available_bytes"))
    level = report.get("level")
    if level not in LEVELS or report.get("status") not in {"ok", "error", "attention"}:
        raise ValueError("Invalid disk observation")
    # A complete newer measurement after a cleanup is the current disk fact.
    if "after_used_percent" in report or "after_available_bytes" in report:
        percent = finite_number(report.get("after_used_percent"), maximum=100)
        available = integer(report.get("after_available_bytes"))
        rank = sum(percent >= threshold for threshold in (70, 75, 80, 85))
        if rank == 0 and level != "normal" and percent >= 68:
            rank = 1
    else:
        rank = max(LEVELS[level], sum(percent >= threshold for threshold in (70, 75, 80, 85)))
    state = "critical" if rank == 4 or available <= 8 * GIB else "normal"
    if state == "normal" and (rank > 0 or available <= 12 * GIB):
        state = "attention"
    if (
        previous is not None
        and previous.source_id == source.source_id
        and previous.target_id == source.target_id
        and previous.condition == "disk-pressure"
        and previous.observed_at < now <= previous.expires_at
    ):
        if previous.state == "critical" and available <= 10 * GIB:
            state = "critical"
        elif previous.state in {"attention", "critical"} and state == "normal":
            if percent >= 68 or available <= 14 * GIB:
                state = "attention"
    metrics = {
        "used_percent": percent,
        "available_bytes": available,
        "pressure_level": rank,
        "report_age_seconds": now - stamp,
    }
    growth = report.get("growth_bytes_per_hour")
    if growth is not None:
        metrics["growth_bytes_per_hour"] = finite_number(growth, minimum=-(2**63 - 1))
    attribution = report.get("attribution")
    reasons = report.get("reasons", [])
    if (
        not isinstance(reasons, list)
        or len(reasons) > 64
        or any(not isinstance(reason, str) for reason in reasons)
    ):
        raise ValueError("Invalid disk observation reasons")
    needed = report.get("needs_attribution")
    if type(needed) is not bool:
        raise ValueError("Disk attribution policy is unavailable")
    if "attribution_unknown" in reasons or (
        needed and (not isinstance(attribution, dict) or attribution.get("known") is not True)
    ):
        attribution_state = "unknown"
    else:
        attribution_state = "normal"
    monitor_state = "normal"
    if report.get("after_disk_error"):
        monitor_state = "unknown"
        state = "unknown"
    elif report["status"] == "error":
        monitor_state = "attention"
    return [
        observation(
            source,
            "disk-pressure",
            state,
            {
                "normal": "磁盘空间正常",
                "attention": "磁盘空间需要留意",
                "critical": "磁盘空间已到紧急线",
                "unknown": "磁盘最新空间无法确认",
            }[state],
            now=now,
            metrics=metrics,
        ),
        observation(
            source,
            "disk-attribution",
            attribution_state,
            "磁盘归因不可确认" if attribution_state == "unknown" else "磁盘归因观察正常",
            now=now,
        ),
        observation(
            source,
            "disk-observer",
            monitor_state,
            "磁盘看护观察正常" if monitor_state == "normal" else "磁盘看护报告需要核对",
            now=now,
        ),
    ]


def collect_disk(source, *, now, previous=None):
    try:
        return evaluate_disk(source, read_json(source.report_file), now=now, previous=previous)
    except (OSError, ValueError, TypeError, KeyError):
        return unavailable_disk(source, now=now)
