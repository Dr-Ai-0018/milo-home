"""Interval CPU observations with bounded state in an explicit private directory."""

import hashlib
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from pydantic import Field, StrictInt, field_validator, model_validator

from .house_collectors import Source, integer, observation, positive_seconds
from .house_source_files import (
    absolute_file,
    read_bytes,
    read_json,
    state_lock,
    write_private_json,
)
from .schemas import InputModel


@dataclass(frozen=True, kw_only=True)
class CpuSource(Source):
    stat_file: Path
    boot_id_file: Path
    state_file: Path
    max_gap_seconds: int = 90

    def __post_init__(self):
        super().__post_init__()
        for path in (self.stat_file, self.boot_id_file, self.state_file):
            absolute_file(path)
        for path in (self.stat_file, self.boot_id_file):
            if self.state_file.is_relative_to(path.parent):
                raise ValueError("CPU state must be separate from source directories")
        positive_seconds(self.max_gap_seconds)

    @property
    def sampling_id(self):
        return hashlib.sha256(
            (str(self.stat_file) + "\0" + str(self.boot_id_file)).encode()
        ).hexdigest()


class CpuPoint(InputModel):
    observed_at: int = Field(strict=True, ge=0)
    boot_id: str
    counters: tuple[StrictInt, ...] = Field(min_length=8, max_length=8)

    @field_validator("boot_id")
    @classmethod
    def canonical_boot(cls, value):
        if str(UUID(value)) != value:
            raise ValueError("CPU sample requires a canonical boot identity")
        return value

    @field_validator("counters")
    @classmethod
    def valid_counters(cls, value):
        for number in value:
            integer(number)
        return value


class CpuState(InputModel):
    version: int = Field(default=1, strict=True, ge=1, le=1)
    source_id: str
    target_id: str
    sampling_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    point: CpuPoint
    high_seconds: int = Field(default=0, strict=True, ge=0)
    low_seconds: int = Field(default=0, strict=True, ge=0)
    alarm_active: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def valid_streaks(self):
        if self.high_seconds and self.low_seconds:
            raise ValueError("CPU high and low streaks cannot overlap")
        if self.high_seconds > 300 or self.low_seconds > 180:
            raise ValueError("CPU streak exceeds its retained bound")
        return self


def parse_cpu(stat_bytes, boot_bytes, *, now):
    fields = stat_bytes.decode("ascii").splitlines()[0].split()
    if len(fields) < 9 or fields[0] != "cpu":
        raise ValueError("CPU aggregate counters are unavailable")
    if any(not value.isdecimal() for value in fields[1:9]):
        raise ValueError("CPU counters must be unsigned integers")
    return CpuPoint(
        observed_at=now,
        boot_id=boot_bytes.decode("ascii").strip(),
        counters=tuple(int(value) for value in fields[1:9]),
    )


def advance_cpu(source, current, *, previous=None):
    now = current.observed_at
    high = low = 0
    active = False
    busy = None
    if previous is not None:
        if (
            previous.source_id != source.source_id
            or previous.target_id != source.target_id
            or previous.sampling_id != source.sampling_id
        ):
            raise ValueError("CPU state belongs to another source registration")
        active = previous.alarm_active
        before = previous.point
        gap = now - before.observed_at
        deltas = [
            right - left for left, right in zip(before.counters, current.counters, strict=True)
        ]
        if (
            before.boot_id == current.boot_id
            and 0 < gap <= source.max_gap_seconds
            and all(delta >= 0 for delta in deltas)
            and sum(deltas) > 0
        ):
            busy = 100 * (1 - (deltas[3] + deltas[4]) / sum(deltas))
            if busy >= 80:
                high = min(300, previous.high_seconds + gap)
            elif busy <= 65:
                low = min(180, previous.low_seconds + gap)
            if high >= 300:
                active = True
            elif low >= 180:
                active = False
    state = CpuState(
        source_id=source.source_id,
        target_id=source.target_id,
        sampling_id=source.sampling_id,
        point=current,
        high_seconds=high,
        low_seconds=low,
        alarm_active=active,
    )
    conclusion = "unknown" if busy is None else "attention" if active else "normal"
    metrics = {
        "high_seconds": high,
        "low_seconds": low,
    }
    if busy is not None:
        metrics["busy_percent"] = round(busy, 3)
    return (
        observation(
            source,
            "cpu-sustained",
            conclusion,
            {
                "normal": "CPU区间观察正常，持续报警条件未触发",
                "attention": "CPU持续高负载，等待连续低负载恢复",
                "unknown": "CPU采样基线不足、断档或身份变化",
            }[conclusion],
            now=now,
            metrics=metrics,
        ),
        state,
    )


def collect_cpu(source, *, now):
    try:
        integer(now)
        with state_lock(source.state_file):
            try:
                previous = CpuState.model_validate(read_json(source.state_file))
            except FileNotFoundError:
                previous = None
            current = parse_cpu(
                read_bytes(source.stat_file, limit=262144),
                read_bytes(source.boot_id_file, limit=128),
                now=now,
            )
            result, state = advance_cpu(source, current, previous=previous)
            write_private_json(source.state_file, state.model_dump(mode="json"))
            return result
    except (OSError, ValueError, TypeError, IndexError, UnicodeError):
        return observation(
            source, "cpu-sustained", "unknown", "CPU来源或私有采集状态不可用", now=now
        )
