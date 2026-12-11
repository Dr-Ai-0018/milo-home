"""Explicit collector registrations and bounded systemd property observations."""

import math
import re
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .house_observations import Observation
from .house_source_files import absolute_file


@dataclass(frozen=True, kw_only=True)
class Source:
    source_id: str
    target_id: str
    validity_seconds: int = 120

    def __post_init__(self):
        Observation(
            source_id=self.source_id,
            target_id=self.target_id,
            condition="registration",
            state="unknown",
            observed_at=0,
            expires_at=0,
            summary="登记核对",
        )
        positive_seconds(self.validity_seconds)


@dataclass(frozen=True, kw_only=True)
class BackupSource(Source):
    config_file: Path
    state_file: Path | None = None
    health_unit: str | None = None
    observation_file: Path | None = None
    max_age_seconds: int = 35 * 60

    def __post_init__(self):
        super().__post_init__()
        absolute_file(self.config_file)
        if self.observation_file is not None:
            absolute_file(self.observation_file)
        elif self.state_file is None or self.health_unit is None:
            raise ValueError(
                "Backup source requires an observation or legacy state and health unit"
            )
        if self.state_file is not None:
            absolute_file(self.state_file)
        if self.health_unit is not None:
            checked_unit(self.health_unit, "service")
        positive_seconds(self.max_age_seconds)


@dataclass(frozen=True, kw_only=True)
class DiskSource(Source):
    report_file: Path
    max_age_seconds: int = 30 * 60

    def __post_init__(self):
        super().__post_init__()
        absolute_file(self.report_file)
        positive_seconds(self.max_age_seconds)


def positive_seconds(value):
    if type(value) is not int or not 1 <= value <= 7 * 86400:
        raise ValueError("Collector periods must be bounded positive integer seconds")


def checked_unit(unit, suffix):
    if not isinstance(unit, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_.@:-]{0,190}\." + suffix, unit
    ):
        raise ValueError("Monitoring requires an exact registered systemd unit")


def observation(source, condition, state, summary, *, now, metrics=None, expires_at=None):
    return Observation(
        source_id=source.source_id,
        target_id=source.target_id,
        condition=condition,
        state=state,
        observed_at=now,
        expires_at=now + source.validity_seconds if expires_at is None else expires_at,
        summary=summary,
        metrics={} if metrics is None else metrics,
    )


def integer(value, *, minimum=0):
    if type(value) is not int or not minimum <= value <= 2**63 - 1:
        raise ValueError("Invalid monitor integer")
    return value


def finite_number(value, *, minimum=0, maximum=2**63 - 1):
    if (
        type(value) not in (int, float)
        or not math.isfinite(value)
        or not minimum <= value <= maximum
    ):
        raise ValueError("Invalid monitor number")
    return value


def timestamp(value):
    if type(value) is int:
        return integer(value)
    if not isinstance(value, str) or not value or len(value) > 80:
        raise ValueError("Unavailable systemd timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        parsed = datetime.strptime(value, "%a %Y-%m-%d %H:%M:%S UTC").replace(tzinfo=UTC)
    if parsed.tzinfo is None:
        raise ValueError("Systemd timestamp must include a timezone")
    return integer(int(parsed.timestamp()))


UNIT_PROPERTIES = (
    "LoadState",
    "ActiveState",
    "SubState",
    "UnitFileState",
    "Result",
    "ExecMainStatus",
    "ExecMainStartTimestamp",
    "ExecMainExitTimestamp",
    "LastTriggerUSec",
    "NextElapseUSecRealtime",
    "NextElapseUSecMonotonic",
)


def systemd_properties(unit):
    checked_unit(unit, "(?:service|timer)")
    result = subprocess.run(
        ["systemctl", "show", "--no-pager", "--property=" + ",".join(UNIT_PROPERTIES), unit],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
        env={
            "PATH": "/usr/bin:/bin",
            "LANG": "C",
            "LC_ALL": "C",
            "TZ": "UTC",
        },
    )
    if result.returncode or len(result.stdout) > 32768:
        raise ValueError("Systemd observations are unavailable")
    values = {}
    for line in result.stdout.splitlines():
        name, separator, value = line.partition("=")
        if not separator or name not in UNIT_PROPERTIES or name in values:
            raise ValueError("Unexpected systemd observation")
        values[name] = value
    return values
