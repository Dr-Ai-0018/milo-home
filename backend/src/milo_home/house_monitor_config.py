"""Separate collector and sender configuration; neither contains model credentials."""

from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, StrictInt, model_validator

from .house_collectors import BackupSource, DiskSource
from .house_collectors_units import UnitSource
from .house_cpu import CpuSource
from .house_source_files import absolute_file
from .schemas import InputModel


class CollectorConfiguration(InputModel):
    version: int = Field(default=1, strict=True, ge=1, le=1)
    state_directory: Path
    spool_directory: Path
    spool_uid: StrictInt = Field(ge=0)
    backup: BackupSource | None = None
    capacity_file: Path | None = None
    disk: DiskSource | None = None
    cpu: CpuSource | None = None
    units: list[UnitSource] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def separated_paths(self):
        for path in (self.state_directory, self.spool_directory):
            absolute_file(path)
        if self.state_directory == self.spool_directory:
            raise ValueError("Collector state and sender spool must be separate")
        if self.capacity_file is not None:
            absolute_file(self.capacity_file)
            if self.backup is None:
                raise ValueError("Capacity observation requires a registered backup target")
        sources = [item for item in (self.backup, self.disk, self.cpu) if item] + self.units
        keys = [(item.source_id, item.target_id) for item in sources]
        if not keys or len(keys) != len(set(keys)):
            raise ValueError("Explicit, distinct monitor sources are required")
        if self.cpu and self.cpu.state_file.parent != self.state_directory:
            raise ValueError("CPU state must stay in the collector state directory")
        return self


class SenderConfiguration(InputModel):
    version: int = Field(default=1, strict=True, ge=1, le=1)
    spool_directory: Path
    state_directory: Path
    endpoint: str
    origin: str
    credential_file: Path

    @model_validator(mode="after")
    def restricted_endpoint(self):
        for path in (self.spool_directory, self.state_directory, self.credential_file):
            absolute_file(path)
        endpoint = urlsplit(self.endpoint)
        origin = urlsplit(self.origin)
        if (
            endpoint.scheme not in {"http", "https"}
            or endpoint.username
            or endpoint.password
            or endpoint.query
            or endpoint.fragment
            or endpoint.path != "/api/house-alerts/intake"
            or endpoint.scheme == "http"
            and endpoint.hostname not in {"127.0.0.1", "::1"}
            or (origin.scheme, origin.netloc) != (endpoint.scheme, endpoint.netloc)
            or origin.path
            or origin.query
            or origin.fragment
            or origin.username
            or origin.password
            or self.state_directory == self.spool_directory
        ):
            raise ValueError("Sender requires a fixed same-origin intake URL without redirects")
        return self
