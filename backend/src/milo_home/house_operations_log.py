"""Private emergency logs can be imported as audit, never as new execution."""

import hashlib
import os
import time
from pathlib import Path
from uuid import UUID

from pydantic import Field

from .codex_config import private_create, private_read
from .house_operations_models import OperationRecord
from .schemas import InputModel


class LocalOperationLog(InputModel):
    version: int = Field(default=1, strict=True, ge=1, le=1)
    database: Path
    database_device: int = Field(strict=True, ge=0)
    database_inode: int = Field(strict=True, gt=0)
    run_id: UUID
    recorded_at: int = Field(strict=True, ge=0)
    record: OperationRecord


def save_local(database, device, inode, run_id, record, destination, *, clock=time.time):
    if os.geteuid() != 0:
        raise ValueError("Emergency logs require the original root execution identity")
    if not database.is_absolute() or database.parent.resolve() != database.parent:
        raise ValueError("An explicit original database path is required")
    document = LocalOperationLog(
        database=database,
        database_device=device,
        database_inode=inode,
        run_id=run_id,
        recorded_at=int(clock()),
        record=record,
    )
    private_create(destination, (document.model_dump_json() + "\n").encode())
    return {
        "saved": True,
        "run_id": str(run_id),
        "phase": record.phase,
        "authorizes_action": False,
    }


def import_local(store, path):
    if os.geteuid() != 0 or path.stat().st_uid != 0:
        raise ValueError("Only the original private root log can be imported")
    payload = private_read(path, limit=24576)
    document = LocalOperationLog.model_validate_json(payload)
    metadata = store.database.path.stat()
    if document.database != store.database.path or (
        document.database_device,
        document.database_inode,
    ) != (metadata.st_dev, metadata.st_ino):
        raise ValueError("The emergency log belongs to another database identity")
    return store.record(
        document.run_id,
        document.record,
        logged_at=document.recorded_at,
        origin_sha256=hashlib.sha256(payload).hexdigest(),
    )
