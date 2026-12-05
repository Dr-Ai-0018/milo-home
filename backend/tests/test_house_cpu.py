import fcntl
import os
from dataclasses import replace
from uuid import UUID

import pytest

from milo_home.house_cpu import CpuPoint, CpuSource, advance_cpu, collect_cpu, parse_cpu

BOOT = str(UUID(int=1))
NOW = 1_800_000_000


def source(tmp_path):
    sources = tmp_path / "sources"
    sources.mkdir()
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    return CpuSource(
        source_id="cpu-host",
        target_id="host-cpu",
        stat_file=sources / "stat",
        boot_id_file=sources / "boot_id",
        state_file=private / "cpu.json",
    )


def point(index, *, busy=90, boot=BOOT, offset=0):
    return CpuPoint(
        observed_at=NOW + index * 60 + offset,
        boot_id=boot,
        counters=(index * busy, 0, 0, index * (100 - busy), 0, 0, 0, 0),
    )


def test_cpu_needs_five_full_high_intervals_then_three_low_to_recover(tmp_path):
    selected = source(tmp_path)
    result, state = advance_cpu(selected, point(0))
    assert result.state == "unknown"
    for index in range(1, 6):
        result, state = advance_cpu(selected, point(index), previous=state)
        assert result.state == ("attention" if index == 5 else "normal")
    assert state.alarm_active and state.high_seconds == 300
    counters = list(state.point.counters)
    for index in range(6, 9):
        counters[0] += 60
        counters[3] += 40
        current = CpuPoint(observed_at=NOW + index * 60, boot_id=BOOT, counters=tuple(counters))
        result, state = advance_cpu(selected, current, previous=state)
        assert result.state == ("normal" if index == 8 else "attention")


@pytest.mark.parametrize("break_kind", ["gap", "clock", "boot", "counter", "zero_delta"])
def test_cpu_discontinuities_never_prove_a_five_minute_streak(tmp_path, break_kind):
    selected = source(tmp_path)
    _, state = advance_cpu(selected, point(0))
    for index in range(1, 5):
        _, state = advance_cpu(selected, point(index), previous=state)
    candidate = point(5)
    if break_kind == "gap":
        candidate = point(6)
    elif break_kind == "clock":
        candidate = point(5, offset=-120)
    elif break_kind == "boot":
        candidate = point(5, boot=str(UUID(int=2)))
    elif break_kind == "counter":
        candidate = candidate.model_copy(update={"counters": (0, 0, 0, 500, 0, 0, 0, 0)})
    else:
        candidate = candidate.model_copy(update={"counters": state.point.counters})
    result, state = advance_cpu(selected, candidate, previous=state)
    assert result.state == "unknown" and state.high_seconds == 0


def test_cpu_mid_band_does_not_recover_a_firing_alarm(tmp_path):
    selected = source(tmp_path)
    _, state = advance_cpu(selected, point(0))
    for index in range(1, 6):
        _, state = advance_cpu(selected, point(index), previous=state)
    current = state.point.model_copy(
        update={
            "observed_at": NOW + 360,
            "counters": (520, 0, 0, 80, 0, 0, 0, 0),
        }
    )
    result, state = advance_cpu(selected, current, previous=state)
    assert result.state == "attention" and state.low_seconds == 0


def test_cpu_file_collection_writes_only_private_state_and_keeps_corruption(tmp_path):
    selected = source(tmp_path)
    selected.boot_id_file.write_text(BOOT + "\n")
    selected.stat_file.write_text("cpu 0 0 0 100 0 0 0 0 0 0\ncpu0 0 0 0 100 0 0 0 0\n")
    assert collect_cpu(selected, now=NOW).state == "unknown"
    selected.stat_file.write_text("cpu 90 0 0 110 0 0 0 0 0 0\n")
    assert collect_cpu(selected, now=NOW + 60).metrics["busy_percent"] == 90
    assert {path.name for path in selected.stat_file.parent.iterdir()} == {"stat", "boot_id"}
    assert selected.state_file.stat().st_mode & 0o777 == 0o600
    selected.state_file.write_text("corrupt private state")
    result = collect_cpu(selected, now=NOW + 120)
    assert result.state == "unknown"
    assert selected.state_file.read_text() == "corrupt private state"


def test_cpu_refuses_concurrent_state_and_source_directory_writes(tmp_path):
    selected = source(tmp_path)
    lock = os.open(selected.state_file.with_name("cpu.json.lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert collect_cpu(selected, now=NOW).state == "unknown"
        assert not selected.state_file.exists()
    finally:
        os.close(lock)
    with pytest.raises(ValueError):
        replace(selected, state_file=selected.stat_file.parent / "state.json")


def test_parse_cpu_accepts_aggregate_only_and_excludes_guest_double_counting():
    parsed = parse_cpu(b"cpu 80 0 0 20 0 0 0 0 999 999\n", BOOT.encode(), now=NOW)
    assert parsed.counters == (80, 0, 0, 20, 0, 0, 0, 0)
    with pytest.raises(ValueError):
        parse_cpu(b"cpu 80 0 0 -1 0 0 0 0\n", BOOT.encode(), now=NOW)
