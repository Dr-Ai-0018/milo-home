#!/usr/bin/python3
"""Read one restricted local gateway view; no provider key or model endpoint is used."""

import argparse
import json
import os
import re
import stat
import subprocess
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("/etc/milo-home/activity-billing-reader.json"),
    )
    args = parser.parse_args()
    path = args.config
    if not path.is_absolute() or path.resolve() != path:
        raise ValueError("Reader configuration path must be canonical")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        metadata = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_uid != os.geteuid()
            or metadata.st_mode & 0o077
            or metadata.st_size > 4096
        ):
            raise ValueError("Reader configuration must be private")
        config = json.load(stream)
    if set(config) != {"container", "database", "role", "view"}:
        raise ValueError("Unknown reader configuration")
    if any(
        not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_-]{0,62}", v) for v in config.values()
    ):
        raise ValueError("Invalid reader identifiers")
    command = [
        "/usr/bin/docker",
        "exec",
        "-i",
        config["container"],
        "psql",
        "-X",
        "-q",
        "-U",
        config["role"],
        "-d",
        config["database"],
        "-At",
        "-v",
        "ON_ERROR_STOP=1",
    ]
    query = (
        "BEGIN READ ONLY; SET LOCAL statement_timeout='2s'; SELECT observation FROM "
        + config["view"]
        + "; ROLLBACK;"
    )
    result = subprocess.run(
        command, input=query, text=True, capture_output=True, timeout=4, check=False
    )
    if result.returncode or len(result.stdout) > 64 * 1024:
        raise ValueError("Read-only gateway observation unavailable")
    value = json.loads(result.stdout)
    if not isinstance(value, dict):
        raise TypeError("Gateway observation must be one object")
    print(json.dumps(value, separators=(",", ":")))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        raise SystemExit("Read-only activity billing observation unavailable") from None
