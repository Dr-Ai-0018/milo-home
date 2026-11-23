"""Apply exact original content commands and their receipts in one SQL transaction."""

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from uuid import UUID, uuid5

from .autonomous_content_scope import authorize_content, require_owner
from .autonomous_files import read_sealed
from .autonomous_results import require_delivery, sealed_result
from .errors import ApiError
from .public_notes import PublicNotes
from .public_work_records import saved_content
from .public_works import PublicWorks


class _ContentTransaction:
    """Reuse the existing lifecycle inside the caller's transaction; never commit twice."""

    def __init__(self, connection):
        self.connection = connection

    @contextmanager
    def connect(self, *, write=False):
        yield self.connection


def _public_id(content_id, file_id):
    return str(uuid5(UUID(content_id), "activity-file:" + str(file_id)))


def _work_copy(connection, action, attempt_id, private_store):
    content = action.work.model_dump(mode="json")
    assets = []
    for identity in action.file_ids:
        item = connection.execute(
            "SELECT id,filename,size_bytes,sha256 FROM autonomous_files "
            "WHERE attempt_id=? AND id=?",
            (attempt_id, str(identity)),
        ).fetchone()
        if item is None:
            raise ApiError(409, "activity_file_not_owned", "只可选择本轮明确交回的封存文件。")
        data = read_sealed(private_store, attempt_id, item)
        assets.append(({**dict(item), "id": _public_id(str(action.content_id), identity)}, data))
    content["files"] = [
        _public_id(str(action.content_id), identity) for identity in content["files"]
    ]
    if content["cover"]:
        content["cover"]["asset_id"] = _public_id(
            str(action.content_id), content["cover"]["asset_id"]
        )
    return content, assets


def _saved_whitelist(connection, action):
    draft = connection.execute(
        "SELECT file_ids FROM autonomous_content_actions WHERE kind=? AND content_id=? "
        "AND revision=? AND operation='draft' AND state='draft' ORDER BY updated_at DESC LIMIT 1",
        (action.kind, str(action.content_id), action.revision),
    ).fetchone()
    if draft is None or set(json.loads(draft["file_ids"])) != set(map(str, action.file_ids)):
        raise ApiError(
            409, "activity_file_whitelist_changed", "请明确选择该修订原有的完整文件集合。"
        )
    if action.kind == "work":
        content = saved_content(connection, str(action.content_id), action.revision)
        selected = set(content["files"])
        if content["cover"]:
            selected.add(content["cover"]["asset_id"])
        if selected != {
            _public_id(str(action.content_id), identity) for identity in action.file_ids
        }:
            raise ApiError(409, "activity_file_whitelist_changed", "作品文件与原活动白名单不同。")


class AutonomousContent:
    def __init__(self, database, clock, *, private_store=None, public_store=None):
        self.database, self.clock = database, clock
        self.private_store, self.public_store = private_store, public_store

    def apply(self, attempt_id):
        with self.database.snapshot() as connection:
            result = sealed_result(connection, attempt_id)
            actions = list(getattr(result, "actions", [])) if result else []
        for action in actions:
            try:
                self._apply_one(attempt_id, action)
            except (ApiError, ValueError) as error:
                # Temporary storage failures may be retried with the same sealed command.
                transient = isinstance(error, ApiError) and error.status == 503
                self._failure(
                    attempt_id,
                    action,
                    "needs_reconciliation" if transient else "failed",
                    error.code if isinstance(error, ApiError) else "invalid_content",
                )
            except (OSError, sqlite3.Error):
                # The mutation and success receipt commit together. Inspect that receipt
                # before retrying: a lost commit response cannot publish a second time.
                self._failure(attempt_id, action, "needs_reconciliation", "storage_unavailable")

    def _apply_one(self, attempt_id, action):
        with self.database.connect(write=True) as connection:
            previous = self._previous(connection, attempt_id, action)
            if previous is not None and previous["state"] != "needs_reconciliation":
                return dict(previous)
            collision = connection.execute(
                "SELECT 1 FROM autonomous_content_actions WHERE action_id=? AND attempt_id!=?",
                (str(action.action_id), attempt_id),
            ).fetchone()
            if collision:
                raise ApiError(409, "activity_action_exists", "这个内容动作编号已被另一轮使用。")
            authorize_content(connection, attempt_id, action)
            require_owner(connection, attempt_id, action)
            facade = _ContentTransaction(connection)
            service = (
                PublicNotes(facade, clock=self.clock)
                if action.kind == "note"
                else PublicWorks(facade, store=self.public_store, clock=self.clock)
            )
            table = "public_notes" if action.kind == "note" else "public_works"
            current = connection.execute(
                f"SELECT * FROM {table} WHERE id=?", (str(action.content_id),)
            ).fetchone()
            if current is not None and action.expected_version == 0:
                raise ApiError(
                    409, "activity_content_changed", "这个内容已保存，请使用当前确切版本。"
                )
            if action.operation == "draft":
                saved = self._draft(connection, service, action, attempt_id)
            else:
                if current is None or current["version"] != action.expected_version:
                    raise ApiError(
                        409, "activity_content_changed", "内容版本已改变，原动作未执行。"
                    )
                expected_revision = (
                    current["published_revision"]
                    if action.operation == "withdraw" and current["published_revision"]
                    else current["latest_revision"]
                )
                if expected_revision != action.revision:
                    raise ApiError(409, "activity_content_changed", "原动作指定的内容修订已改变。")
                _saved_whitelist(connection, action)
                saved = getattr(service, action.operation)(
                    str(action.content_id), action.expected_version
                )
            state = {"draft": "draft", "publish": "published", "withdraw": "withdrawn"}[
                action.operation
            ]
            return self._record(connection, attempt_id, action, state, saved["version"])

    def _draft(self, connection, service, action, attempt_id):
        assets = {}
        if action.kind == "work":
            content, selected = _work_copy(connection, action, attempt_id, self.private_store)
            assets["assets"] = selected
        else:
            content = action.note.model_dump(mode="json")
        if action.expected_version == 0:
            saved = service.create(str(action.content_id), content, **assets)
        else:
            saved = service.revise(
                str(action.content_id), content, action.expected_version, **assets
            )
        if saved["latest_revision"] != action.revision:
            raise ApiError(409, "activity_content_changed", "草稿未写入指定修订，原动作未执行。")
        return saved

    @staticmethod
    def _previous(connection, attempt_id, action):
        row = connection.execute(
            "SELECT * FROM autonomous_content_actions WHERE attempt_id=? AND action_id=?",
            (attempt_id, str(action.action_id)),
        ).fetchone()
        if (
            row is not None
            and row["request_digest"]
            != hashlib.sha256(action.model_dump_json().encode()).hexdigest()
        ):
            raise ValueError("Original content action differs from its sealed command")
        return row

    def _failure(self, attempt_id, action, state, reason):
        with self.database.connect(write=True) as connection:
            previous = self._previous(connection, attempt_id, action)
            if previous is None or previous["state"] == "needs_reconciliation":
                self._record(connection, attempt_id, action, state, None, reason)

    def _record(self, connection, attempt_id, action, state, version, reason=None):
        digest = hashlib.sha256(action.model_dump_json().encode()).hexdigest()
        connection.execute(
            "INSERT INTO autonomous_content_actions VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(attempt_id,action_id) DO UPDATE SET state=excluded.state,"
            "revision=excluded.revision,content_version=excluded.content_version,"
            "reason=excluded.reason,updated_at=excluded.updated_at",
            (
                attempt_id,
                str(action.action_id),
                digest,
                action.kind,
                action.operation,
                str(action.content_id),
                state,
                action.revision if version else None,
                version,
                json.dumps(list(map(str, action.file_ids))),
                reason,
                int(self.clock()),
            ),
        )
        return dict(self._previous(connection, attempt_id, action))


def read_publications(database, user_id, attempt_id):
    with database.snapshot() as connection:
        attempt = require_delivery(connection, user_id, attempt_id)
        try:
            result = sealed_result(connection, attempt_id)
        except ValueError as error:
            raise ApiError(503, "autonomous_unavailable", "原活动内容动作需要核对。") from error
        if result is None:
            raise ApiError(503, "autonomous_unavailable", "这次活动的内容动作仍待核对。")
        rows = connection.execute(
            "SELECT * FROM autonomous_content_actions WHERE attempt_id=? ORDER BY updated_at,rowid",
            (attempt_id,),
        ).fetchall()
        by_id = {row["action_id"]: row for row in rows}
        views = []
        for action in getattr(result, "actions", []):
            row = by_id.get(str(action.action_id))
            state = (
                "failed"
                if attempt["ended_at"] is not None and attempt["state"] != "completed"
                else "needs_reconciliation"
            )
            revision, updated = None, attempt["terminal_at"]
            if row is not None:
                state, revision, updated = row["state"], row["revision"], row["updated_at"]
                if state in {"draft", "published", "withdrawn"}:
                    table = "public_notes" if action.kind == "note" else "public_works"
                    current = connection.execute(
                        f"SELECT * FROM {table} WHERE id=?", (row["content_id"],)
                    ).fetchone()
                    was_public = (
                        row["state"] in {"published", "withdrawn"}
                        or connection.execute(
                            "SELECT 1 FROM autonomous_content_actions "
                            "WHERE kind=? AND content_id=? "
                            "AND revision=? AND state='published' LIMIT 1",
                            (action.kind, row["content_id"], revision),
                        ).fetchone()
                        is not None
                    )
                    state = (
                        "published"
                        if current["published_revision"] == revision
                        else ("withdrawn" if was_public else "draft")
                    )
                    updated = max(updated, current["updated_at"])
            views.append(
                {
                    "action_id": str(action.action_id),
                    "kind": action.kind,
                    "state": state,
                    "content_id": str(action.content_id) if revision else None,
                    "revision": revision,
                    "updated_at": updated,
                    "file_ids": list(map(str, action.file_ids)),
                }
            )
        return {"attempt_id": attempt_id, "publications": views}
