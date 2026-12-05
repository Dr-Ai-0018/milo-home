"""Bounded source reads and writes restricted to a separate private state directory."""

import fcntl
import json
import math
import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

MAX_SOURCE_BYTES = 1024 * 1024


def absolute_file(path: Path):
    if not isinstance(path, Path) or not path.is_absolute() or path.resolve() != path:
        raise ValueError("Monitor files require explicit canonical absolute paths")


def read_bytes(path: Path, *, limit=MAX_SOURCE_BYTES):
    absolute_file(path)
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or before.st_mode & 0o022
            or before.st_size > limit
        ):
            raise ValueError("Monitor source must be a bounded ordinary file")
        content = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
    if len(content) > limit or (
        before.st_dev,
        before.st_ino,
        before.st_size,
        before.st_mtime_ns,
        before.st_ctime_ns,
    ) != (
        after.st_dev,
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
        after.st_ctime_ns,
    ):
        raise ValueError("Monitor source changed during observation")
    return content


def json_object(content: bytes):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate monitor field")
            result[key] = value
        return result

    def invalid_constant(_):
        raise ValueError("Nonfinite monitor value")

    try:
        value = json.loads(content, object_pairs_hook=unique, parse_constant=invalid_constant)
    except (RecursionError, UnicodeError, OverflowError) as exc:
        raise ValueError("Invalid monitor document") from exc
    if not isinstance(value, dict):
        raise ValueError("Monitor source must contain an object")
    pending = [(value, 0)]
    while pending:
        item, depth = pending.pop()
        if depth > 32:
            raise ValueError("Monitor document is nested too deeply")
        if isinstance(item, dict):
            pending.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            pending.extend((child, depth + 1) for child in item)
        elif isinstance(item, float) and not math.isfinite(item):
            raise ValueError("Nonfinite monitor value")
    return value


def read_json(path: Path):
    return json_object(read_bytes(path))


def private_parent(path: Path):
    absolute_file(path)
    info = path.parent.stat()
    if info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("Collector state requires an existing private owned directory")


@contextmanager
def state_lock(path: Path):
    private_parent(path)
    lock = path.with_name(path.name + ".lock")
    descriptor = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
            or info.st_mode & 0o077
        ):
            raise ValueError("Invalid collector state lock")
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


def write_private_json(path: Path, value):
    private_parent(path)
    if path.exists():
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
            or info.st_mode & 0o077
        ):
            raise ValueError("Invalid collector state file")
    content = (json.dumps(value, allow_nan=False, sort_keys=True) + "\n").encode()
    if len(content) > 16384:
        raise ValueError("Collector state exceeds its bound")
    descriptor, temporary = tempfile.mkstemp(prefix=".house-state-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)
