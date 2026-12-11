"""A fixed machine principal and durable, owner-visible state-change notifications."""

import hashlib
import json
import secrets
import time
from uuid import UUID, uuid4

from .errors import ApiError
from .house_alert_configuration import configuration as configuration
from .house_alert_models import AlertPolicy
from .house_observations import Observation


def require_registration(database, connection, *, enabled=False):
    row = configuration(connection)
    if row is None:
        raise ApiError(404, "house_alerts_unconfigured", "还没有接通运维提醒。")
    policy = AlertPolicy.model_validate_json(row["body"])
    metadata = database.path.stat()
    if (metadata.st_dev, metadata.st_ino) != (row["database_device"], row["database_inode"]):
        raise ApiError(409, "house_alerts_binding_changed", "提醒入口需先核对原数据库身份。")
    if enabled and not policy.enabled:
        raise ApiError(403, "house_alerts_disabled", "值守投递当前已关闭。")
    return row, policy


def credential_hash(credential):
    return hashlib.sha256(credential.encode()).hexdigest()


class HouseAlertStore:
    def __init__(self, database, *, clock=time.time):
        self.database = database
        self.clock = clock

    def configure(self, policy, credential, expected_revision):
        if policy.wake_enabled:
            from .house_alert_capabilities import require_wakeup_available

            require_wakeup_available()
        if not isinstance(credential, str) or len(credential) < 32 or len(credential) > 256:
            raise ValueError("An explicit, bounded machine credential is required")
        now = int(self.clock())
        metadata = self.database.path.stat()
        with self.database.connect(write=True) as connection:
            old = configuration(connection)
            if (old["revision"] if old else 0) != expected_revision:
                raise ValueError("Alert registration revision changed")
            if old and (
                old["owner_id"] != str(policy.owner_id)
                or old["conversation_id"] != str(policy.conversation_id)
                or old["credential_hash"] != credential_hash(credential)
                or now < old["created_at"]
            ):
                raise ValueError("Changing alert identity requires explicit reconciliation")
            thread = connection.execute(
                "SELECT id FROM threads WHERE owner_id=?", (str(policy.owner_id),)
            ).fetchone()
            if not thread:
                raise ValueError("The alert owner must already exist")
            conversation = connection.execute(
                "SELECT * FROM conversations WHERE id=?", (str(policy.conversation_id),)
            ).fetchone()
            if conversation is None:
                connection.execute(
                    "INSERT INTO conversations(id,thread_id,kind,title,created_at) "
                    "VALUES (?,?,'letter','运维提醒',?)",
                    (str(policy.conversation_id), thread["id"], now),
                )
            elif conversation["thread_id"] != thread["id"] or conversation["kind"] != "letter":
                raise ValueError("The fixed alert conversation must belong to its owner")
            if policy.wake_enabled:
                from .shared_billing_configuration import configuration as billing_configuration
                from .shared_billing_configuration import registration as billing_registration

                billing = billing_configuration(connection)
                if billing is None or not billing_registration(billing).enabled:
                    raise ValueError("Alert wakeup requires a registered shared dollar gate")
            revision = expected_revision + 1
            connection.execute(
                "INSERT INTO house_alert_revisions VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    revision,
                    old["machine_id"] if old else str(uuid4()),
                    str(policy.owner_id),
                    str(policy.conversation_id),
                    credential_hash(credential),
                    policy.model_dump_json(),
                    metadata.st_dev,
                    metadata.st_ino,
                    now,
                ),
            )
            connection.execute(
                "INSERT INTO house_alert_policy VALUES (1,?) ON CONFLICT(id) "
                "DO UPDATE SET revision=excluded.revision",
                (revision,),
            )
        return {
            "revision": revision,
            "enabled": policy.enabled,
            "wake_enabled": policy.wake_enabled,
        }

    def receive(self, credential, request_id, observation):
        request_id = str(UUID(str(request_id)))
        observation = Observation.model_validate(observation)
        body = observation.model_dump_json()
        digest = hashlib.sha256(body.encode()).hexdigest()
        now = int(self.clock())
        with self.database.connect(write=True) as connection:
            row, policy = require_registration(self.database, connection, enabled=True)
            if not secrets.compare_digest(row["credential_hash"], credential_hash(credential)):
                raise ApiError(401, "house_alerts_unauthorized", "值守凭据无效。")
            if (observation.source_id, observation.target_id) not in {
                (target.source_id, target.target_id) for target in policy.targets
            }:
                raise ApiError(403, "house_alerts_target_rejected", "观察来源或对象未登记。")
            previous = connection.execute(
                "SELECT * FROM house_alert_intake WHERE request_id=?", (request_id,)
            ).fetchone()
            if previous:
                if previous["digest"] != digest:
                    raise ApiError(409, "idempotency_conflict", "原投递标识的内容发生变化。")
                return intake_view(previous), False
            if observation.observed_at > now:
                raise ApiError(409, "house_alerts_clock_invalid", "观察时间晚于当前时间。")
            event_id, outcome = self._observe(connection, row, policy, observation, body, now)
            connection.execute(
                "INSERT INTO house_alert_intake VALUES (?,?,?,?,?,?)",
                (request_id, row["revision"], digest, event_id, outcome, now),
            )
            return {"request_id": request_id, "event_id": event_id, "outcome": outcome}, True

    def _observe(self, connection, registration, policy, observation, body, now):
        key = (observation.source_id, observation.target_id, observation.condition)
        previous = connection.execute(
            "SELECT * FROM house_alert_states WHERE source_id=? AND target_id=? AND condition=?",
            key,
        ).fetchone()
        if (
            observation.expires_at <= now
            or previous
            and observation.observed_at < previous["observed_at"]
        ):
            return None, "stale"
        if previous and now < previous["received_at"]:
            raise ApiError(409, "house_alerts_clock_invalid", "收件时间发生回退。")
        if previous and observation.observed_at == previous["observed_at"]:
            if previous["observation"] != body:
                raise ApiError(
                    409, "house_alerts_observation_conflict", "同一时刻的观察内容不一致。"
                )
            return None, "unchanged"
        incident = previous["incident_id"] if previous else None
        first_seen = previous["first_seen_at"] if previous else observation.observed_at
        if observation.state != "normal" and (not previous or previous["state"] == "normal"):
            incident = str(uuid4())
            first_seen = observation.observed_at
        notified = previous["notified_state"] if previous else None
        notified_at = previous["notified_at"] if previous else None
        changed = observation.state != notified and not (
            notified is None and observation.state == "normal"
        )
        urgent = observation.state == "critical" and notified != "critical"
        recovery = observation.state == "normal" and notified not in {None, "normal"}
        due = notified_at is None or now >= notified_at + policy.cooldown_seconds
        emit = changed and (due or urgent or recovery)
        event_id = str(uuid4()) if emit else None
        if emit:
            connection.execute(
                "INSERT INTO house_alert_events(id,revision,incident_id,conversation_id,"
                "source_id,target_id,condition,state,observed_at,first_seen_at,"
                "received_at,observation) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    event_id,
                    registration["revision"],
                    incident,
                    registration["conversation_id"],
                    *key,
                    observation.state,
                    observation.observed_at,
                    first_seen,
                    now,
                    body,
                ),
            )
        connection.execute(
            "INSERT INTO house_alert_states VALUES (?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(source_id,target_id,condition) DO UPDATE SET "
            "state=excluded.state,incident_id=excluded.incident_id,first_seen_at=excluded.first_seen_at,"
            "observed_at=excluded.observed_at,received_at=excluded.received_at,"
            "notified_state=excluded.notified_state,notified_at=excluded.notified_at,"
            "observation=excluded.observation",
            (
                *key,
                observation.state,
                incident,
                first_seen,
                observation.observed_at,
                now,
                observation.state if emit else notified,
                now if emit else notified_at,
                body,
            ),
        )
        return event_id, "recorded" if emit else "cooldown" if changed else "unchanged"

    def conversation(self, owner):
        with self.database.snapshot() as connection:
            row = configuration(connection)
            return {
                "conversation_id": row["conversation_id"]
                if row and row["owner_id"] == owner
                else None
            }

    def list_events(self, owner, conversation_id, *, before=None, limit=50):
        with self.database.snapshot() as connection:
            row, policy = require_registration(self.database, connection)
            if row["owner_id"] != owner or row["conversation_id"] != conversation_id:
                raise ApiError(404, "conversation_not_found", "没有找到这段交流。")
            rows = connection.execute(
                "SELECT e.*,r.body AS receipt FROM house_alert_events e "
                "LEFT JOIN house_alert_receipts r ON r.run_id=e.run_id "
                "WHERE e.conversation_id=? AND (? IS NULL OR e.sequence<?) "
                "ORDER BY e.sequence DESC LIMIT ?",
                (conversation_id, before, before, limit + 1),
            ).fetchall()
            events = []
            for event in rows[:limit]:
                observation = json.loads(event["observation"])
                receipt = json.loads(event["receipt"])["body"] if event["receipt"] else None
                events.append(
                    {
                        **{
                            key: event[key]
                            for key in (
                                "id",
                                "sequence",
                                "incident_id",
                                "source_id",
                                "target_id",
                                "condition",
                                "state",
                                "observed_at",
                                "first_seen_at",
                                "received_at",
                                "delivery_state",
                            )
                        },
                        "summary": observation["summary"],
                        "receipt": receipt,
                    }
                )
            return {
                "events": events,
                "next_before": rows[limit - 1]["sequence"] if len(rows) > limit else None,
                "has_more": len(rows) > limit,
                "wake_enabled": policy.enabled and policy.wake_enabled,
            }


def intake_view(row):
    return {key: row[key] for key in ("request_id", "event_id", "outcome")}
