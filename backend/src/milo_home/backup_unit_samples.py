"""Read multiple service identities per systemctl call without relying on row order."""

import subprocess

from .work_stop import identity_shape

FIELDS = ("Id", "LoadState", "ActiveState", "ControlGroup", "InvocationID", "MainPID")


def sample_units(identities, run):
    for identity in identities:
        identity_shape(identity)
    units = [identity["unit"] for identity in identities]
    if not 1 <= len(units) <= 32 or len(set(units)) != len(units):
        raise ValueError("Invalid unit sample size or duplicate units")
    result = run(
        ["systemctl", "show", *units, "--property=" + ",".join(FIELDS)],
        capture_output=True,
        text=True,
        timeout=3,
    )
    if result.returncode:
        raise subprocess.CalledProcessError(result.returncode, result.args)
    samples = {}
    for block in result.stdout.strip().split("\n\n"):
        lines = block.splitlines()
        row = dict(line.split("=", 1) for line in lines)
        if len(lines) != len(FIELDS) or row.keys() != set(FIELDS):
            raise ValueError("Incomplete unit sample")
        unit = row.pop("Id")
        if unit not in units or unit in samples:
            raise ValueError("Unexpected unit identity")
        samples[unit] = row
    if samples.keys() != set(units):
        raise ValueError("Unit omitted from sample")
    return samples
