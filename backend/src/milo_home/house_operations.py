"""Durable pre-action and result records bound to one original alert run."""

import json
import time
from uuid import UUID

from .errors import ApiError
from .house_alert_models import AlertPolicy
from .house_alert_store import require_registration
from .house_operations_models import OperationRecord


class HouseOperations:
    def __init__(self, database, *, clock=time.time):
        self.database = database
        self.clock = clock

    def record(self, run_id, value, *, logged_at=None, origin_sha256=None):
        run_id = str(UUID(str(run_id)))
        record = OperationRecord.model_validate(value)
        now = int(self.clock())
        stamp = now if logged_at is None else logged_at
        if (
            type(stamp) is not int
            or not 0 <= stamp <= now
            or (logged_at is None) != (origin_sha256 is None)
        ):
            raise ValueError("Invalid original audit time or log identity")
        with self.database.connect(write=True) as connection:
            registration, _ = require_registration(self.database, connection)
            event = bound_event(connection, run_id, str(record.event_id), registration["owner_id"])
            old = connection.execute(
                "SELECT * FROM house_operation_records WHERE action_id=? AND phase=?",
                (str(record.action_id), record.phase),
            ).fetchone()
            if old:
                if (
                    old["body"] != record.model_dump_json()
                    or old["run_id"] != run_id
                    or logged_at is not None
                    and (old["recorded_at"] != stamp or old["origin_sha256"] != origin_sha256)
                ):
                    raise ApiError(409, "house_ops_conflict", "原操作记录的内容发生变化。")
                return receipt(old)
            if record.phase == "after":
                require_before(connection, run_id, record, stamp)
            else:
                if logged_at is None:
                    require_live(
                        connection, registration, event, now, changing=record.phase == "before"
                    )
                elif not event["created_at"] <= stamp < event["deadline_at"]:
                    raise ValueError("An emergency pre-action log must belong to its run window")
                require_new_action(connection, event, record)
            cursor = connection.execute(
                "INSERT INTO house_operation_records "
                "(run_id,event_id,incident_id,action_id,phase,body,recorded_at,"
                "published_at,origin_sha256) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    str(record.event_id),
                    event["incident_id"],
                    str(record.action_id),
                    record.phase,
                    record.model_dump_json(),
                    stamp,
                    now,
                    origin_sha256,
                ),
            )
            return {
                "sequence": cursor.lastrowid,
                "run_id": run_id,
                "action_id": str(record.action_id),
                "phase": record.phase,
                "recorded_at": stamp,
                "published_at": now,
            }

    def history(self, owner, conversation_id, *, before=None, limit=50):
        with self.database.snapshot() as connection:
            registration, _ = require_registration(self.database, connection)
            if (registration["owner_id"], registration["conversation_id"]) != (
                owner,
                conversation_id,
            ):
                raise ApiError(404, "conversation_not_found", "没有找到这段交流。")
            rows = connection.execute(
                "SELECT o.* FROM house_operation_records o JOIN runs r ON r.id=o.run_id "
                "WHERE r.conversation_id=? AND (? IS NULL OR o.sequence<?) "
                "ORDER BY o.sequence DESC LIMIT ?",
                (conversation_id, before, before, limit + 1),
            ).fetchall()
            return {
                "records": [
                    {
                        **json.loads(row["body"]),
                        "published_at": row["published_at"],
                        "origin": "local_log" if row["origin_sha256"] else "live",
                        **{
                            key: row[key]
                            for key in ("sequence", "run_id", "incident_id", "recorded_at")
                        },
                    }
                    for row in rows[:limit]
                ],
                "next_before": rows[limit - 1]["sequence"] if len(rows) > limit else None,
                "has_more": len(rows) > limit,
            }


def receipt(row):
    return {
        key: row[key]
        for key in ("sequence", "run_id", "action_id", "phase", "recorded_at", "published_at")
    }


def bound_event(connection, run_id, event_id, owner):
    row = connection.execute(
        "SELECT e.*,r.status AS run_status,r.stop_reason,r.deadline_at,r.created_at,"
        "r.conversation_id AS run_conversation_id FROM house_alert_events e "
        "JOIN house_alert_run_events x ON x.event_id=e.id JOIN runs r ON r.id=x.run_id "
        "JOIN reply_run_scopes s ON s.run_id=r.id JOIN threads t ON t.id=r.thread_id "
        "WHERE x.run_id=? AND e.id=? AND s.owner_id=? AND t.owner_id=?",
        (run_id, event_id, owner, owner),
    ).fetchone()
    if row is None or row["conversation_id"] != row["run_conversation_id"]:
        raise ApiError(409, "house_ops_scope_changed", "操作记录必须沿原运行和报警身份。")
    return row


def require_live(connection, registration, event, now, *, changing):
    policy = AlertPolicy.model_validate_json(registration["body"])
    current = connection.execute(
        "SELECT observation,state,incident_id FROM house_alert_states "
        "WHERE source_id=? AND target_id=? AND condition=?",
        (event["source_id"], event["target_id"], event["condition"]),
    ).fetchone()
    if (
        not policy.enabled
        or not policy.wake_enabled
        or event["revision"] != registration["revision"]
        or event["run_status"] != "running"
        or event["stop_reason"]
        or not event["created_at"] <= now < event["deadline_at"]
        or current is None
        or changing
        and (current["state"] == "normal" or current["incident_id"] != event["incident_id"])
        or not json.loads(current["observation"])["observed_at"]
        <= now
        < json.loads(current["observation"])["expires_at"]
    ):
        raise ApiError(409, "house_ops_not_live", "本轮已停止、观察失效或异常已恢复，先核现场。")


def require_before(connection, run_id, record, now):
    old = connection.execute(
        "SELECT * FROM house_operation_records WHERE action_id=? AND phase='before'",
        (str(record.action_id),),
    ).fetchone()
    if old is None:
        raise ApiError(409, "house_ops_before_missing", "先保存动手前记录，不能补写成已经做过。")
    previous = OperationRecord.model_validate_json(old["body"])
    if (
        old["run_id"] != run_id
        or old["event_id"] != str(record.event_id)
        or previous.action != record.action
        or previous.target != record.target
        or now < old["recorded_at"]
    ):
        raise ApiError(409, "house_ops_scope_changed", "结果必须对应原动作、对象和时间顺序。")


def require_new_action(connection, event, record):
    previous = connection.execute(
        "SELECT 1 FROM house_operation_records WHERE action_id=? LIMIT 1",
        (str(record.action_id),),
    ).fetchone()
    if previous:
        raise ApiError(409, "house_ops_conflict", "原动作已有记录，不得重解释为新的动作。")
    if record.phase == "before" and record.action == "restart":
        existing = connection.execute(
            "SELECT 1 FROM house_operation_records WHERE incident_id=? AND phase='before' "
            "AND json_extract(body,'$.action')='restart' "
            "AND json_extract(body,'$.target.kind')=? AND json_extract(body,'$.target.name')=?",
            (event["incident_id"], record.target.kind, record.target.name),
        ).fetchone()
        if existing:
            raise ApiError(
                409, "house_ops_restart_used", "同一异常的该对象已尝试重启，保留结果待查。"
            )


def require_complete(connection, run_id):
    if connection.execute("PRAGMA user_version").fetchone()[0] < 45:
        return
    if connection.execute(
        "SELECT 1 FROM house_operation_records b WHERE b.run_id=? AND b.phase='before' "
        "AND NOT EXISTS (SELECT 1 FROM house_operation_records a "
        "WHERE a.action_id=b.action_id AND a.phase='after') LIMIT 1",
        (run_id,),
    ).fetchone():
        raise ValueError("An operation has no confirmed result audit; retain its unknown outcome")
