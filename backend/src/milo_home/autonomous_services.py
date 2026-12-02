"""Activity-specific registration, reusing shared evidence and fault semantics."""

import re
import time

from .automatic_services import (
    SERVICE_TTL,
    observation_current,
    service_database_matches,
)
from .autonomous_storage import policy_row
from .errors import ApiError
from .execution_control import execution_busy
from .execution_health import latest_status
from .execution_lock import execution_lock
from .management_lease import current_boot


def service_row(connection):
    return connection.execute("SELECT * FROM autonomous_service WHERE id=1").fetchone()


def require_service(connection, *, revision=None, starting=False):
    row = service_row(connection)
    if row is None or not service_database_matches(connection, row):
        raise ApiError(409, "activity_service_unavailable", "活动服务尚未登记或原库身份待核对。")
    if revision is not None and row["revision"] != revision:
        raise ApiError(409, "activity_service_changed", "活动服务登记已变化。")
    if starting and (not row["enabled"] or row["fault_code"]):
        raise ApiError(409, "activity_service_closed", "活动服务暂不接受新启动。")
    return row


def service_scope(row, policy):
    return bool(
        policy is not None
        and row["workspace_id"] == policy["workspace_id"]
        and row["workspace_revision"] == policy["workspace_revision"]
    )


def service_view(connection, now, boot):
    row = service_row(connection)
    if row is None:
        return {
            "state": "disabled",
            "reason": "not_registered",
            "observed_at": now,
            "expires_at": now + 30,
        }
    observed = row["checked_at"] if row["checked_at"] is not None else row["updated_at"]
    values = {"observed_at": observed, "expires_at": observed + SERVICE_TTL}
    network = latest_status(connection, row["owner_id"], "activity", now)
    if network:
        values.update(
            failure_category=network["category"],
            failure_at=network["failed_at"],
            retry_at=network["retry_at"],
        )
    if not service_database_matches(connection, row) or not observation_current(row, now, boot):
        return {**values, "state": "unknown", "reason": "unavailable"}
    if row["fault_code"]:
        return {**values, "state": "faulted", "reason": "last_start_failed"}
    if not row["enabled"]:
        return {**values, "state": "disabled", "reason": None}
    if network and network["clock_invalid"]:
        return {**values, "state": "unknown", "reason": "unavailable"}
    if network and network["blocked_reason"]:
        return {**values, "state": "faulted", "reason": "dependency_blocked"}
    if network and network["retry_at"]:
        values["expires_at"] = min(values["expires_at"], network["retry_at"])
        return {**values, "state": "cooldown", "reason": "dependency_cooldown"}
    if not row["timer_active"]:
        return {**values, "state": "unknown", "reason": "unavailable"}
    return {**values, "state": "scheduled", "reason": None}


class AutonomousServices:
    def __init__(self, database, clock=time.time, *, boot=None):
        self.database = database
        self.clock = clock
        self.boot = current_boot() if boot is None else boot

    def configure(self, runtime, timer_unit, *, enabled=False):
        if runtime.native_policy is None:
            raise ValueError("Activity service requires the original native policy")
        runtime.verify_execution_rules()
        if not re.fullmatch(r"[A-Za-z0-9_.@-]+\.timer", timer_unit) or type(enabled) is not bool:
            raise ValueError("An explicit activity timer and boolean enablement are required")
        with execution_lock(self.database) as lease:
            with self.database.snapshot() as connection:
                policy = policy_row(connection)
                if policy is None or policy["workspace_id"] is None:
                    raise ValueError("Configure the original activity workspace first")
            linked = runtime.check_activity_binding(
                policy["workspace_id"], policy["workspace_revision"], lease=lease
            )
            native_digest = runtime.native_policy.digest
            with self.database.connect(write=True) as connection:
                if execution_busy(connection):
                    raise ApiError(409, "run_busy", "先核对原执行占用再登记服务。")
                if connection.execute(
                    "SELECT 1 FROM automatic_services WHERE owner_id!=?", (linked.owner_id,)
                ).fetchone():
                    raise ValueError("Automatic entries must use the same original account")
                old = service_row(connection)
                now = int(self.clock())
                restoring = old is not None and not service_database_matches(connection, old)
                if old and old["fault_code"] and not (restoring and not enabled):
                    raise ApiError(409, "activity_service_faulted", "先核对活动故障再显式恢复。")
                if old and now < max(old["updated_at"], old["checked_at"] or 0):
                    raise ValueError("Activity service clock moved backwards")
                connection.execute(
                    "INSERT INTO autonomous_service "
                    "(id,owner_id,binding_id,fingerprint,native_policy_digest,workspace_id,workspace_revision,"
                    "timer_unit,database_device,database_inode,enabled,revision,updated_at) "
                    "VALUES (1,?,?,?,?,?,?,?,?,?,?,1,?) ON CONFLICT(id) DO UPDATE SET "
                    "owner_id=excluded.owner_id,binding_id=excluded.binding_id,fingerprint=excluded.fingerprint,"
                    "native_policy_digest=excluded.native_policy_digest,workspace_id=excluded.workspace_id,"
                    "workspace_revision=excluded.workspace_revision,timer_unit=excluded.timer_unit,"
                    "database_device=excluded.database_device,database_inode=excluded.database_inode,"
                    "enabled=excluded.enabled,revision=autonomous_service.revision+1,updated_at=excluded.updated_at,"
                    "checked_at=NULL,checked_boot=NULL,timer_active=0",
                    (
                        linked.owner_id,
                        linked.binding_id,
                        linked.fingerprint,
                        native_digest,
                        policy["workspace_id"],
                        policy["workspace_revision"],
                        timer_unit,
                        linked.database_device,
                        linked.database_inode,
                        int(enabled),
                        now,
                    ),
                )
            runtime._identity(lease)

    def observe(self, *, timer_active):
        with self.database.connect(write=True) as connection:
            row = require_service(connection)
            now = int(self.clock())
            self._clock(row, now)
            connection.execute(
                "UPDATE autonomous_service SET checked_at=?,checked_boot=?,timer_active=? "
                "WHERE id=1",
                (now, self.boot, int(timer_active)),
            )

    @staticmethod
    def _clock(row, now):
        if now < max(row["updated_at"], row["checked_at"] or 0):
            raise ValueError("Activity service clock moved backwards")

    def fault(self, code):
        if code not in {
            "configuration_error",
            "execution_failed",
            "invalid_result",
            "needs_reconciliation",
            "interrupted",
        }:
            raise ValueError("Unknown activity service fault")
        with self.database.connect(write=True) as connection:
            require_service(connection)
            connection.execute(
                "UPDATE autonomous_service SET fault_code=coalesce(fault_code,?) WHERE id=1",
                (code,),
            )

    def disable(self):
        with self.database.connect(write=True) as connection:
            row = require_service(connection)
            now = int(self.clock())
            self._clock(row, now)
            connection.execute(
                "UPDATE autonomous_service SET enabled=0,revision=revision+1,updated_at=?,"
                "checked_at=?,checked_boot=? WHERE id=1",
                (now, now, self.boot),
            )

    def resume(self):
        with execution_lock(self.database), self.database.connect(write=True) as connection:
            row = require_service(connection)
            if execution_busy(connection):
                raise ApiError(409, "run_busy", "原活动执行尚未核对。")
            if connection.execute(
                "SELECT 1 FROM autonomous_results r "
                "JOIN autonomous_attempts a ON a.id=r.attempt_id "
                "WHERE a.state='completed' AND NOT EXISTS "
                "(SELECT 1 FROM autonomous_applications WHERE attempt_id=a.id)"
            ).fetchone():
                raise ApiError(409, "activity_choice_pending", "先补保存原活动决定再恢复。")
            now = int(self.clock())
            self._clock(row, now)
            connection.execute(
                "UPDATE autonomous_service SET enabled=1,fault_code=NULL,revision=revision+1,"
                "updated_at=?,"
                "checked_at=NULL,checked_boot=NULL,timer_active=0 WHERE id=1",
                (now,),
            )
