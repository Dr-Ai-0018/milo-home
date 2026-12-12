"""Disposable transport copies survive ambiguous delivery without duplicate alerts."""

import pytest
from test_house_alert_intake import alerts as alerts
from test_house_alert_intake import observation

from milo_home.house_alert_models import AlertIntakeView
from milo_home.house_monitor import collect_once, deliver_once
from milo_home.house_monitor_config import CollectorConfiguration, SenderConfiguration
from milo_home.house_monitor_spool import enqueue, read_pending
from milo_home.house_observations import Observation


@pytest.fixture
def transport(tmp_path):
    spool, state = tmp_path / "spool", tmp_path / "sender"
    spool.mkdir(mode=0o700)
    state.mkdir(mode=0o700)
    key = state / "machine.key"
    key.write_text("synthetic-machine-key-for-alert-tests-only\n")
    key.chmod(0o600)
    config = SenderConfiguration(
        spool_directory=spool,
        state_directory=state,
        credential_file=key,
        endpoint="http://127.0.0.1:9999/api/house-alerts/intake",
        origin="http://127.0.0.1:9999",
    )
    return config


def test_lost_response_retries_same_key_and_server_intake_once(transport, alerts):
    import os

    store, policy, now = alerts
    fact = Observation.model_validate(observation(now[0]))
    key = enqueue(transport.spool_directory, os.geteuid(), fact)
    calls = []

    def sender(config, credential, request_id, received):
        calls.append(request_id)
        receipt, _ = store.receive(credential, request_id, received)
        if len(calls) == 1:
            raise OSError("synthetic response lost after server commit")
        return AlertIntakeView.model_validate(receipt)

    assert deliver_once(transport, now=now[0], sender=sender)["delivery_unknown"]
    assert (transport.spool_directory / (key + ".json")).exists()
    assert deliver_once(transport, now=now[0] + 1, sender=sender)["outcome"] == "cooldown"
    assert deliver_once(transport, now=now[0] + 31, sender=sender)["acknowledged"] == 1
    assert calls == [key, key]
    assert not list(transport.spool_directory.glob("*.json"))
    assert len(store.list_events(str(policy.owner_id), str(policy.conversation_id))["events"]) == 1


@pytest.mark.parametrize(
    "url",
    [
        "http://external.example/api/house-alerts/intake",
        "http://127.0.0.1:9999/arbitrary",
        "https://user:secret@host.example/api/house-alerts/intake",
    ],
)
def test_sender_rejects_unsafe_or_unbound_targets(transport, url):
    with pytest.raises(ValueError):
        SenderConfiguration.model_validate({**transport.model_dump(), "endpoint": url})


def test_target_change_preserves_spool_and_refuses_credential_reroute(transport):
    import os

    fact = Observation.model_validate(observation(10000))
    enqueue(transport.spool_directory, os.geteuid(), fact)
    deliver_once(transport, now=10000, sender=lambda *_: (_ for _ in ()).throw(OSError()))
    changed = transport.model_copy(
        update={
            "endpoint": "http://127.0.0.1:9998/api/house-alerts/intake",
            "origin": "http://127.0.0.1:9998",
        }
    )
    with pytest.raises(ValueError, match="target or identity"):
        deliver_once(changed, now=10060, sender=lambda *_: pytest.fail("Must not send"))
    assert len(list(transport.spool_directory.glob("*.json"))) == 1


def test_death_after_first_post_keeps_durable_target_binding(transport):
    import os

    enqueue(transport.spool_directory, os.geteuid(), Observation.model_validate(observation(10000)))

    def die_after_post(*_):
        raise SystemExit("synthetic process death after remote commit")

    with pytest.raises(SystemExit):
        deliver_once(transport, now=10000, sender=die_after_post)
    changed = transport.model_copy(
        update={
            "endpoint": "http://127.0.0.1:9998/api/house-alerts/intake",
            "origin": "http://127.0.0.1:9998",
        }
    )
    with pytest.raises(ValueError, match="target or identity"):
        deliver_once(changed, now=10060, sender=lambda *_: pytest.fail("Must not reroute"))
    assert len(list(transport.spool_directory.glob("*.json"))) == 1


def test_fourteen_observations_each_minute_drain_without_backlog(transport):
    import os

    calls = []

    def accept(config, credential, request_id, fact):
        calls.append(request_id)
        return AlertIntakeView(request_id=request_id, event_id=None, outcome="unchanged")

    for tick in range(4):
        for offset in range(14):
            fact = Observation.model_validate(
                observation(10000 + tick * 60, summary=f"registered fact {offset}")
            )
            enqueue(transport.spool_directory, os.geteuid(), fact)
        result = deliver_once(transport, now=10000 + tick * 60, sender=accept)
        assert result["acknowledged"] == 14
        assert not list(transport.spool_directory.glob("*.json"))
    assert len(set(calls)) == 56


def test_sender_yields_before_oneshot_deadline(transport, monkeypatch):
    import os

    from milo_home import house_monitor

    enqueue(transport.spool_directory, os.geteuid(), Observation.model_validate(observation(10000)))
    times = iter([0, 21])
    monkeypatch.setattr(house_monitor.time, "monotonic", lambda: next(times, 21))
    result = deliver_once(transport, now=10000, sender=lambda *_: pytest.fail("Time budget spent"))
    assert result["acknowledged"] == 0
    assert len(list(transport.spool_directory.glob("*.json"))) == 1


def test_cpu_collector_only_writes_registered_state_and_transport(transport, tmp_path):
    import os

    inputs, state = tmp_path / "inputs", tmp_path / "collector"
    inputs.mkdir(mode=0o700)
    state.mkdir(mode=0o700)
    cpu = inputs / "stat"
    boot = inputs / "boot"
    cpu.write_text("cpu 10 0 5 100 0 0 0 0\n")
    boot.write_text("c10abbf6-d899-452e-a173-c75b905f7851\n")
    config = CollectorConfiguration(
        state_directory=state,
        spool_directory=transport.spool_directory,
        spool_uid=os.geteuid(),
        cpu={
            "source_id": "host-cpu",
            "target_id": "host",
            "stat_file": cpu,
            "boot_id_file": boot,
            "state_file": state / "cpu.json",
        },
    )
    before = {path: path.read_bytes() for path in inputs.iterdir()}
    assert collect_once(config, now=10000) == {"collected": 1, "model_calls": 0}
    assert before == {path: path.read_bytes() for path in inputs.iterdir()}
    pending = list(transport.spool_directory.glob("*.json"))
    assert len(pending) == 1 and read_pending(pending[0]).state == "unknown"
    assert (state / "monitor.json").exists()
    assert not (inputs / "cpu.json").exists()


def test_spool_does_not_follow_symlinks_or_overwrite_other_files(transport, tmp_path):
    import os

    external = tmp_path / "preserved"
    external.write_bytes(b"keep")
    fact = Observation.model_validate(observation(10000))
    key = enqueue(transport.spool_directory, os.geteuid(), fact)
    path = transport.spool_directory / (key + ".json")
    path.unlink()
    path.symlink_to(external)
    with pytest.raises(ValueError):
        read_pending(path)
    assert external.read_bytes() == b"keep"


def test_collector_marks_unobserved_units_unknown_before_oneshot_deadline(
    transport, tmp_path, monkeypatch
):
    import os

    from milo_home import house_monitor

    state = tmp_path / "collector"
    state.mkdir(mode=0o700)
    config = CollectorConfiguration(
        state_directory=state,
        spool_directory=transport.spool_directory,
        spool_uid=os.geteuid(),
        units=[
            {
                "source_id": "systemd",
                "target_id": "synthetic-api",
                "unit": "synthetic-api.service",
                "kind": "runtime",
                "max_age_seconds": 180,
            }
        ],
    )
    times = iter([0, 21])
    monkeypatch.setattr(house_monitor.time, "monotonic", lambda: next(times, 21))
    monkeypatch.setattr(
        house_monitor, "collect_unit", lambda *_a, **_k: pytest.fail("No time for subprocess")
    )
    assert collect_once(config, now=10000)["collected"] == 1
    pending = list(transport.spool_directory.glob("*.json"))
    assert read_pending(pending[0]).state == "unknown"


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        (["active", None, "active"], ["normal", None, "normal"]),
        (["active", None, None], ["normal", None, "unknown"]),
        (["active", "failed", "active", "active"], ["normal", "attention", None, "normal"]),
        (["active", "inactive", "inactive"], ["normal", None, "attention"]),
        (["active", None, "failed"], ["normal", None, "attention"]),
    ],
)
def test_unit_confirmation_across_ticks(transport, tmp_path, monkeypatch, states, expected):
    import os

    from test_house_units import source

    from milo_home import house_monitor
    from milo_home.house_collectors_units import collect_unit

    state = tmp_path / "collector"
    state.mkdir(mode=0o700)
    config = CollectorConfiguration(
        state_directory=state,
        spool_directory=transport.spool_directory,
        spool_uid=os.geteuid(),
        units=[source()],
    )
    seen = []
    monkeypatch.setattr(house_monitor, "enqueue", lambda _, __, fact: seen.append(fact.state))

    def read(_):
        return {"LoadState": "loaded", "ActiveState": _active}

    def collect(*args, **kwargs):
        return collect_unit(*args, unit_runner=read, **kwargs)

    monkeypatch.setattr(house_monitor, "collect_unit", collect)
    for index, _active in enumerate(states):
        seen.clear()
        collect_once(config, now=10000 + index * 61)
        assert seen == ([] if expected[index] is None else [expected[index]])
