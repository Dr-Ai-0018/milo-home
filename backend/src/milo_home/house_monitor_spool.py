"""Collector-owned facts cross into a sender-owned bounded spool without shell access."""

import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from .house_observations import Observation
from .house_source_files import absolute_file, read_bytes


def require_directory(directory, uid):
    absolute_file(directory)
    info = directory.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o077:
        raise ValueError("Spool directory must be private and owned by its explicit sender")


def enqueue(directory, uid, observation):
    require_directory(directory, uid)
    if os.geteuid() not in {0, uid}:
        raise ValueError("Only the collector or spool owner can submit local observations")
    content = observation.model_dump_json().encode()
    key = uuid5(NAMESPACE_URL, "milo-house-observation:" + hashlib.sha256(content).hexdigest())
    destination = directory / (str(key) + ".json")
    if destination.exists():
        if read_bytes(destination, limit=8192).strip() != content:
            raise ValueError("A pending observation identity changed")
        return str(key)
    if sum(1 for path in directory.iterdir() if path.suffix == ".json") >= 512:
        raise ValueError("Alert spool is full; preserve pending evidence and report sender failure")
    descriptor, temporary = tempfile.mkstemp(prefix=".observation-", dir=directory)
    try:
        os.fchmod(descriptor, 0o600)
        if os.geteuid() == 0 and uid != 0:
            os.fchown(descriptor, uid, -1)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        # The name is content-derived; do not overwrite a conflicting entry.
        os.link(temporary, destination)
        sync_directory(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return str(key)


def read_pending(path):
    if path.name != str(UUID(path.stem)) + ".json":
        raise ValueError("Pending observation filename differs from its identity")
    return Observation.model_validate_json(read_bytes(path, limit=8192))


def sync_directory(directory):
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def acknowledge(path, observation):
    # Deletion is limited to this exact disposable transport copy after durable server intake.
    if read_pending(path) != observation:
        raise ValueError("Pending observation changed before acknowledgement")
    path.unlink()
    sync_directory(path.parent)


def encoded_configuration(configuration):
    data = configuration.model_dump(mode="json")
    if data.get("capacity_file") is None:
        data.pop("capacity_file", None)
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
