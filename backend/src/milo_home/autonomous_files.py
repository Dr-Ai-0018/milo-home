"""Activity-owned handoff snapshots and exact immutable indexes in the shared private store."""

import hashlib
from contextlib import ExitStack
from pathlib import Path

from .autonomous_results import require_delivery, sealed_result
from .errors import ApiError
from .work_artifacts import DIRECTORY_FLAGS
from .work_attachment_source import MAX_TASK_BYTES, _snapshot, _workspace


def published(connection, attempt_id):
    batch = connection.execute(
        "SELECT * FROM autonomous_file_batches WHERE attempt_id=?", (attempt_id,)
    ).fetchone()
    if batch is None:
        return None
    items = connection.execute(
        "SELECT id,filename,size_bytes,sha256 FROM autonomous_files "
        "WHERE attempt_id=? ORDER BY filename",
        (attempt_id,),
    )
    return {"attempt_id": attempt_id, "state": batch["state"], "files": [dict(i) for i in items]}


def read_files(database, user_id, attempt_id):
    with database.snapshot() as connection:
        row = require_delivery(connection, user_id, attempt_id)
        batch = published(connection, attempt_id)
        if batch is not None:
            return batch
        try:
            result = sealed_result(connection, attempt_id)
        except ValueError as error:
            raise ApiError(503, "autonomous_unavailable", "原活动文件选择需要核对。") from error
        state = "pending" if row["ended_at"] is None else "unavailable"
        if result is not None and not getattr(result, "files", []):
            state = "none"
        return {"attempt_id": attempt_id, "state": state, "files": []}


def select_files(database, user_id, attempt_id, file_ids):
    items = {i["id"]: i for i in read_files(database, user_id, attempt_id)["files"]}
    if file_ids is not None and any(key not in items for key in file_ids):
        raise ApiError(404, "activity_file_not_found", "这份文件不属于本次活动成果。")
    if not items:
        raise ApiError(409, "activity_files_unavailable", "这次活动暂时没有可下载的文件。")
    return list(items.values()) if file_ids is None else [items[key] for key in file_ids]


def read_sealed(store, attempt_id, item):
    try:
        if store is None:
            raise ValueError("Private file store is not configured")
        return store.read(attempt_id, item)
    except (OSError, ValueError) as error:
        raise ApiError(503, "activity_files_unavailable", "这份封存文件暂时取不回来。") from error


def _candidates(root, opportunity_id, attempt_id, items, store, policy):
    # Reuse a successful exact copy after SQL failure without touching changed originals.
    with ExitStack() as stack:
        directory = None
        remaining = MAX_TASK_BYTES
        for item in items:
            try:
                data = store.read(attempt_id, item)
            except FileNotFoundError:
                if policy is None:
                    raise ValueError(
                        "Recovery requires an originally validated sealed file"
                    ) from None
                if directory is None:
                    import os

                    directory = _workspace(stack, root)
                    for part in ("activities", opportunity_id, "handoff"):
                        directory = os.open(part, DIRECTORY_FLAGS, dir_fd=directory)
                        stack.callback(os.close, directory)
                data = _snapshot(directory, item["filename"], remaining)
            remaining -= len(data)
            if (
                len(data) != item["size_bytes"]
                or hashlib.sha256(data).hexdigest() != item["sha256"]
            ):
                raise ValueError("Activity file differs from the explicitly selected bytes")
            if policy is not None and (
                not policy.permits(item["filename"])
                or any(secret.encode() in data for secret in policy.sensitive)
            ):
                raise ValueError("Activity file contains protected runtime details")
            yield item, data


def seal_files(runtime, attempt_id, store, *, lease, output_policy=None):
    runtime._identity(lease)
    # Read journal while root, never from a ServiceDatabase transaction.
    root = Path(runtime.journal.binding().cwd)
    with runtime.database.snapshot() as connection:
        result = sealed_result(connection, attempt_id)
        if result is None:
            return None
        previous = published(connection, attempt_id)
        if previous is not None:
            return previous
        execution = connection.execute(
            "SELECT a.opportunity_id,e.binding_id,p.workspace_id,p.workspace_revision,"
            "r.result_digest "
            "FROM autonomous_attempts a JOIN autonomous_execution e ON e.attempt_id=a.id "
            "JOIN autonomous_results r ON r.attempt_id=a.id "
            "JOIN autonomous_opportunities o ON o.id=a.opportunity_id "
            "JOIN autonomous_policy_revisions p ON p.revision=o.policy_revision WHERE a.id=?",
            (attempt_id,),
        ).fetchone()
        items = [item.model_dump(mode="json") for item in getattr(result, "files", [])]
    if items:
        if store is None or store.namespace != "activities":
            raise ValueError("Activity file storage is not configured")
        linked = runtime.check_activity_binding(
            execution["workspace_id"], execution["workspace_revision"], lease=lease
        )
        if linked.binding_id != execution["binding_id"]:
            raise ValueError("Activity files belong to another native binding")
        store.check_workspace(root)
        store.seal(
            attempt_id,
            _candidates(root, execution["opportunity_id"], attempt_id, items, store, output_policy),
        )
    runtime._identity(lease)
    with runtime.database.connect(write=True) as connection:
        connection.execute(
            "INSERT INTO autonomous_file_batches VALUES (?,?,?,?)",
            (
                attempt_id,
                execution["result_digest"],
                "available" if items else "none",
                int(runtime.clock()),
            ),
        )
        connection.executemany(
            "INSERT INTO autonomous_files VALUES (:attempt_id,:id,:filename,:size_bytes,:sha256)",
            [dict(item, attempt_id=attempt_id) for item in items],
        )
        return published(connection, attempt_id)
