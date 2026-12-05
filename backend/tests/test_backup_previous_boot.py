"""A reboot clears process lifetime only after fresh unit and cgroup absence."""

import hashlib
import json
from uuid import uuid4

import pytest
from test_backup_process_evidence import historical_process
from test_execution_control import execution_case as execution_case
from test_paired_backup import capture
from test_paired_backup import paired_case as paired_case
from test_work_stop import stop_case as stop_case
from test_work_tasks import work_case as work_case

from milo_home.backup_process_evidence import observe_family, observe_recorded
from milo_home.paired_backup import verified_generation


def absent_previous_boot(case):
    identity, group, values, _, run = case
    identity["boot_id"] = str(uuid4())
    values.update(
        LoadState="not-found",
        ActiveState="inactive",
        MainPID="0",
        InvocationID="",
        ControlGroup="",
    )
    (group / "cgroup.events").unlink()
    group.rmdir()
    return identity, values, run


def test_previous_boot_requires_two_fresh_absence_samples(stop_case, tmp_path):
    identity, values, run = absent_previous_boot(stop_case)
    report = observe_family(identity, run=run, cgroup_root=tmp_path)
    assert report["absent_observed"]
    assert report["boot_before"] == report["boot_after"] != identity["boot_id"]
    assert report["systemd_before"] == report["systemd_after"] == values
    assert report["cgroup"] == {
        "exists": False,
        "populated": None,
    }
    assert len(stop_case[3]) == 2


@pytest.mark.parametrize(
    "change", ["unit", "pid", "group", "invocation", "cgroup", "reboot", "appears", "invalid-boot"]
)
def test_reboot_never_hides_current_or_unavailable_evidence(
    stop_case, tmp_path, monkeypatch, change
):
    identity, values, original = absent_previous_boot(stop_case)
    if change == "unit":
        values.update(LoadState="loaded")
    elif change == "pid":
        values.update(MainPID="42")
    elif change == "group":
        values.update(ControlGroup=identity["group"])
    elif change == "invocation":
        values.update(InvocationID=identity["invocation"])
    elif change == "cgroup":
        group = tmp_path / identity["group"].lstrip("/")
        group.mkdir()
        (group / "cgroup.events").write_text("populated 0\n")
    elif change == "reboot":
        readings = iter([str(uuid4()), str(uuid4())])
        monkeypatch.setattr("milo_home.backup_process_evidence.boot_id", lambda: next(readings))
    elif change == "invalid-boot":
        monkeypatch.setattr("milo_home.backup_process_evidence.boot_id", lambda: "unavailable")

    def run(command, **options):
        if change == "appears" and stop_case[3]:
            values.update(LoadState="loaded")
        return original(command, **options)

    report = observe_family(identity, run=run, cgroup_root=tmp_path)
    assert not report["absent_observed"]
    assert all(command[1] == "show" for command in stop_case[3])


def test_paired_restore_binds_reboot_proof_without_resolving_unknown_delivery(
    paired_case, stop_case, tmp_path, monkeypatch
):
    from milo_home import paired_backup as module

    root, _, home, _, journal, intent = paired_case
    identity, _, run = absent_previous_boot(stop_case)
    identity = identity | {
        "unit": intent.unit_name,
        "group": "/system.slice/" + intent.unit_name,
    }
    historical_process(
        journal,
        intent.stream_id,
        {
            "kind": "process",
            "phase": "ready",
            **identity,
        },
    )
    original = journal.work_snapshot(intent.stream_id)
    monkeypatch.setattr(
        module,
        "observe_recorded",
        lambda home, **options: observe_recorded(home, run=run, cgroup_root=tmp_path, **options),
    )
    result = capture(paired_case)
    manifest = verified_generation(root / "archive", result["manifest_sha256"], 64 * 1024 * 1024)
    evidence = manifest["process_observations"]
    assert evidence["before"]["recorded_families_absent_observed"]
    assert evidence["after"]["recorded_families_absent_observed"]
    assert not manifest["quiescence_verified"]
    assert journal.work_snapshot(intent.stream_id) == original
    assert journal.outstanding()[0]["delivery"] == "unknown"
    for field in ("boot_after", "systemd_after", "cgroup"):
        changed = json.loads(json.dumps(manifest))
        changed["process_observations"]["after"]["observations"][0].pop(field)
        content = json.dumps(changed).encode()
        (root / "archive/manifest.json").write_bytes(content)
        with pytest.raises(ValueError, match="captured original families"):
            verified_generation(
                root / "archive", hashlib.sha256(content).hexdigest(), 64 * 1024 * 1024
            )
