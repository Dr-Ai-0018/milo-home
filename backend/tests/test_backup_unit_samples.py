"""A partial or changing systemd snapshot cannot certify a quiet backup."""

import subprocess
from uuid import uuid4

import pytest

from milo_home import backup_process_evidence as evidence


@pytest.mark.parametrize("fault", ["none", "missing", "duplicate", "changed", "timeout"])
def test_batched_observations_require_complete_bracketing_samples(tmp_path, monkeypatch, fault):
    families = []
    for _ in range(82):
        unit = "milo-work-" + uuid4().hex + ".service"
        identity = {
            "unit": unit,
            "group": "/system.slice/" + unit,
            "boot_id": evidence.boot_id(),
            "invocation": uuid4().hex,
            "main_pid": 42,
        }
        families.append({"identity": identity})
    monkeypatch.setattr(evidence, "_observation_scope", lambda *a, **kw: (families, None))
    calls = []

    def run(command, **options):
        assert command[:2] == ["systemctl", "show"]
        units = command[2:-1]
        assert 1 <= len(units) <= 32
        calls.append(units)
        blocks = [
            f"Id={unit}\nLoadState=not-found\nActiveState=inactive\n"
            "ControlGroup=\nInvocationID=\nMainPID=0"
            for unit in reversed(units)
        ]
        if len(calls) == 6:
            if fault == "missing":
                blocks.pop()
            if fault == "duplicate":
                blocks[-1] = blocks[0]
            if fault == "changed":
                blocks[0] = blocks[0].replace("MainPID=0", "MainPID=42")
            if fault == "timeout":
                raise subprocess.TimeoutExpired("show", 1)
        return subprocess.CompletedProcess(command, 0, stdout="\n\n".join(blocks))

    report = evidence.observe_recorded(tmp_path, run=run, cgroup_root=tmp_path)
    assert calls[::2] == calls[1::2]
    assert len(calls) == 6
    assert len(report["observations"]) == 82
    assert report["recorded_families_absent_observed"] == (fault == "none")
    if fault == "changed":
        assert not report["observations"][-1]["absent_observed"]
        assert report["observations"][-2]["absent_observed"]
