"""Exact unit registrations, typed health rules and caller-owned confirmation state."""

import re
import subprocess
import time
from dataclasses import dataclass
from typing import Literal

from pydantic import Field

from .house_collectors import (
    Source,
    checked_unit,
    integer,
    observation,
    positive_seconds,
    systemd_properties,
    timestamp,
)
from .house_observations import ObservationState
from .schemas import InputModel


@dataclass(frozen=True, kw_only=True)
class UnitSource(Source):
    unit: str
    kind: Literal["runtime", "timer", "oneshot"]
    max_age_seconds: int
    confirmation_seconds: int = 60

    def __post_init__(self):
        super().__post_init__()
        if self.kind not in {"runtime", "timer", "oneshot"}:
            raise ValueError("Unit kind must be explicitly registered")
        checked_unit(self.unit, "timer" if self.kind == "timer" else "service")
        positive_seconds(self.max_age_seconds)
        positive_seconds(self.confirmation_seconds)


class UnitSample(InputModel):
    source_id: str
    target_id: str
    unit: str
    kind: Literal["runtime", "timer", "oneshot"]
    observed_at: int = Field(strict=True, ge=0)
    state: ObservationState
    candidate: ObservationState
    candidate_since: int = Field(strict=True, ge=0)


def monotonic_seconds(value):
    if not isinstance(value, str) or not value or len(value) > 128:
        raise ValueError("Timer monotonic deadline is unavailable")
    factors = {
        "us": 0.000001,
        "ms": 0.001,
        "s": 1,
        "min": 60,
        "h": 3600,
        "d": 86400,
        "w": 604800,
        # systemd uses a 365.25-day year and one twelfth of it per month.
        "month": 2629800,
        "y": 31557600,
    }
    parts = value.split()
    total = 0.0
    for part in parts:
        match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)([a-z]+)", part)
        if match is None or match[2] not in factors:
            raise ValueError("Invalid timer monotonic deadline")
        total += float(match[1]) * factors[match[2]]
    return total


def unit_conclusion(source, properties, *, now, monotonic_now):
    if properties.get("LoadState") != "loaded":
        return "unknown", False
    active = properties.get("ActiveState")
    if active == "failed":
        return "attention", True
    if source.kind == "runtime":
        if active not in {"active", "inactive", "activating", "deactivating", "reloading"}:
            return "unknown", False
        return ("normal" if active in {"active", "reloading"} else "attention"), False
    if source.kind == "oneshot":
        if active not in {"active", "inactive", "activating", "deactivating"}:
            return "unknown", False
        start = timestamp(properties.get("ExecMainStartTimestamp"))
        if start > now:
            return "unknown", False
        if active in {"active", "activating", "deactivating"}:
            return ("normal" if now - start <= source.max_age_seconds else "attention"), False
        finish = timestamp(properties.get("ExecMainExitTimestamp"))
        if not 0 < start <= finish <= now:
            return "unknown", False
        if now - finish > source.max_age_seconds:
            return "unknown", False
        result = properties.get("Result")
        status = properties.get("ExecMainStatus")
        if result == "success" and status == "0":
            return "normal", False
        if result not in {None, "", "success"} or status not in {None, "", "0"}:
            return "attention", True
        return "unknown", False
    if properties.get("UnitFileState") not in {"enabled", "enabled-runtime"} or active != "active":
        return "attention", False
    if properties.get("LastTriggerUSec"):
        last = timestamp(properties["LastTriggerUSec"])
        if last > now:
            return "unknown", False
        if now - last > source.max_age_seconds:
            return "attention", False
    realtime = properties.get("NextElapseUSecRealtime")
    monotonic = properties.get("NextElapseUSecMonotonic")
    if realtime and realtime != "infinity":
        return ("normal" if timestamp(realtime) >= now - 60 else "attention"), False
    if monotonic and monotonic != "infinity":
        due = monotonic_seconds(monotonic)
        return ("normal" if due >= monotonic_now - 60 else "attention"), False
    # A monotonic timer may have no next deadline while its job is running.
    if properties.get("SubState") == "running":
        last = timestamp(properties.get("LastTriggerUSec"))
        if 0 <= now - last <= source.max_age_seconds:
            return "normal", False
    return "unknown", False


def evaluate_unit(source, properties, *, now, previous=None, monotonic_now=None):
    integer(now)
    try:
        raw, immediate = unit_conclusion(
            source,
            properties,
            now=now,
            monotonic_now=time.monotonic() if monotonic_now is None else monotonic_now,
        )
    except (TypeError, ValueError, OverflowError):
        raw, immediate = "unknown", False
    valid_previous = (
        previous is not None
        and previous.source_id == source.source_id
        and previous.target_id == source.target_id
        and previous.unit == source.unit
        and previous.kind == source.kind
        and previous.candidate_since <= previous.observed_at < now
        and now - previous.observed_at <= source.validity_seconds
    )
    since = now
    if valid_previous and previous.candidate == raw:
        since = previous.candidate_since
    if raw == "unknown" or immediate:
        state = raw
    elif valid_previous and previous.state == raw:
        state = raw
    elif valid_previous and since <= now - source.confirmation_seconds:
        state = raw
    elif previous is None and raw == "normal":
        state = "normal"
    else:
        state = "unknown"
    sample = UnitSample(
        source_id=source.source_id,
        target_id=source.target_id,
        unit=source.unit,
        kind=source.kind,
        observed_at=now,
        state=state,
        candidate=raw,
        candidate_since=since,
    )
    result = observation(
        source,
        "unit-health",
        state,
        {
            "normal": "登记服务观察正常",
            "attention": "登记服务状态异常",
            "unknown": "登记服务观察未知或等待复核",
        }[state],
        now=now,
    )
    return [result], sample


def collect_unit(
    source, *, now=None, unit_runner=systemd_properties, previous=None, monotonic_now=None
):
    try:
        properties = unit_runner(source.unit)
    except (OSError, ValueError, subprocess.SubprocessError):
        properties = {}
    # A short job may start or finish while systemctl is reading properties.
    if now is None:
        now = int(time.time())
    return evaluate_unit(
        source, properties, now=now, previous=previous, monotonic_now=monotonic_now
    )
