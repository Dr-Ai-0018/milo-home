from dataclasses import replace

import pytest

from milo_home.house_collectors_units import UnitSource, collect_unit, evaluate_unit

NOW = 1_800_000_000


def source(kind="runtime", **changes):
    return UnitSource(
        source_id="service-health",
        target_id="home-api",
        unit="milo-home-" + ("maintenance.timer" if kind == "timer" else "api.service"),
        kind=kind,
        max_age_seconds=3600,
        **changes,
    )


def properties(**changes):
    return {
        "LoadState": "loaded",
        "ActiveState": "active",
        **changes,
    }


def test_runtime_failures_and_recovery_require_two_distinct_samples():
    selected = source()
    results, sample = evaluate_unit(selected, properties(), now=NOW)
    assert results[0].state == "normal"
    results, sample = evaluate_unit(
        selected, properties(ActiveState="inactive"), now=NOW + 60, previous=sample
    )
    assert results[0].state == "unknown"
    results, sample = evaluate_unit(
        selected, properties(ActiveState="inactive"), now=NOW + 120, previous=sample
    )
    assert results[0].state == "attention"
    results, sample = evaluate_unit(selected, properties(), now=NOW + 180, previous=sample)
    assert results[0].state == "unknown"
    results, _ = evaluate_unit(selected, properties(), now=NOW + 240, previous=sample)
    assert results[0].state == "normal"


def test_explicit_failed_is_immediate_but_state_cannot_cross_registration():
    selected = source()
    results, sample = evaluate_unit(selected, properties(ActiveState="failed"), now=NOW)
    assert results[0].state == "attention"
    results, _ = evaluate_unit(
        replace(selected, target_id="other-api"), properties(), now=NOW + 60, previous=sample
    )
    assert results[0].state == "unknown"


def test_successful_idle_oneshot_is_healthy_until_evidence_expires():
    selected = source("oneshot")
    props = properties(
        ActiveState="inactive",
        Result="success",
        ExecMainStatus="0",
        ExecMainStartTimestamp=NOW - 100,
        ExecMainExitTimestamp=NOW - 90,
    )
    assert evaluate_unit(selected, props, now=NOW)[0][0].state == "normal"
    assert evaluate_unit(selected, props, now=NOW + 3600)[0][0].state == "unknown"


@pytest.mark.parametrize(
    "deadline",
    [
        {"NextElapseUSecRealtime": NOW + 60},
        {"NextElapseUSecMonotonic": "21h 39min 30.818150s"},
        {
            "SubState": "running",
            "LastTriggerUSec": NOW - 10,
        },
    ],
)
def test_timer_calendar_monotonic_and_running_job(deadline):
    props = properties(UnitFileState="enabled", **deadline)
    assert (
        evaluate_unit(source("timer"), props, now=NOW, monotonic_now=77900)[0][0].state == "normal"
    )


def test_timer_disabled_and_unknown_bus_are_not_healthy():
    selected = source("timer")
    props = properties(UnitFileState="disabled", NextElapseUSecRealtime=NOW + 100)
    results, sample = evaluate_unit(selected, props, now=NOW)
    assert results[0].state == "unknown"
    results, _ = evaluate_unit(selected, props, now=NOW + 60, previous=sample)
    assert results[0].state == "attention"

    def unavailable(_):
        raise PermissionError("private detail")

    results, _ = collect_unit(selected, now=NOW, unit_runner=unavailable)
    assert results[0].state == "unknown" and "private detail" not in str(results)


@pytest.mark.parametrize("unit", ["*.service", "../x.service", "--all.service", "x.service;reboot"])
def test_unit_registration_is_exact(unit):
    with pytest.raises(ValueError):
        replace(source(), unit=unit)


@pytest.mark.parametrize("kind", ["oneshot", "timer"])
def test_collection_uses_property_read_completion(monkeypatch, kind):
    from milo_home import house_collectors_units

    clock = [NOW]
    monkeypatch.setattr(house_collectors_units.time, "time", lambda: clock[0])

    def read(_):
        clock[0] += 1
        if kind == "timer":
            return properties(UnitFileState="enabled", LastTriggerUSec=NOW + 1, SubState="running")
        return properties(
            ActiveState="inactive",
            ExecMainStartTimestamp=NOW - 1,
            ExecMainExitTimestamp=NOW + 1,
            Result="success",
            ExecMainStatus="0",
        )

    facts, sample = collect_unit(source(kind), unit_runner=read)
    assert sample.observed_at == NOW + 1
    assert facts[0].state == "normal"
    assert collect_unit(source(kind), now=NOW, unit_runner=read)[1].state == "unknown"
