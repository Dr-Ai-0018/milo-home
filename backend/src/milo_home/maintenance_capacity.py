"""Publish bounded journal counters without exposing execution identities."""

import sqlite3

from . import journal_capacity
from .backup_process_evidence import MAX_FAMILIES
from .codex_journal import PrivateJournal
from .codex_rpc import ProtocolError
from .house_backup_capacity import BackupCapacity
from .journal_segments import MAX_SEGMENTS, STORAGE_LIMIT
from .journal_storage import version
from .work_creation_records import CHOICE, EVENTS, CreationRecords


def creation_count(home):
    units = set()
    if (home / EVENTS).exists():
        for event in CreationRecords(home).events:
            unit = event.get("connection")
            if not isinstance(unit, str) or not unit:
                raise ValueError("Missing creation connection")
            units.add(unit)
    return len(units) or int((home / CHOICE).exists())


def online_count(connection):
    total = connection.execute("SELECT count(*) FROM streams").fetchone()[0]
    if version(connection) == 3:
        # A sealed stream with later entries is still in the online proof.
        total -= connection.execute(
            "SELECT count(*) FROM stream_archives a WHERE NOT EXISTS "
            "(SELECT 1 FROM entries e WHERE e.stream=a.stream)"
        ).fetchone()[0]
    return total


def capacity_report(home, observed_at):
    try:
        journal = PrivateJournal(home, initialize=False, read_only=True)
        connections = creation_count(home)
        with journal._connect() as connection:
            sizes = journal_capacity.capacity(connection)
            return BackupCapacity(
                observed_at=observed_at,
                families_limit=MAX_FAMILIES,
                hot_bytes_limit=journal_capacity.TOTAL_LIMIT - journal_capacity.STREAM_LIMIT,
                cold_bytes_limit=STORAGE_LIMIT,
                segments_limit=MAX_SEGMENTS,
                families=online_count(connection) + connections,
                hot_bytes=sizes["used_bytes"],
                cold_bytes=sizes.get("archived_bytes", 0),
                segments=sizes.get("archived_streams", 0),
            )
    except (OSError, ValueError, ProtocolError, sqlite3.Error):
        # No successful snapshot is renewed by a failed read.
        return None
