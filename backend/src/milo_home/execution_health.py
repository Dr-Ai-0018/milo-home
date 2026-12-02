"""Persistent dependency cooldown; the existing host lease serializes half-open work."""

from .errors import ApiError
from .native_failure import ADMINISTRATIVE, TRANSIENT
from .native_network_policy import dependency_key


def health_row(connection, dependency):
    return connection.execute(
        "SELECT * FROM execution_dependency_health WHERE dependency=?", (dependency,)
    ).fetchone()


def register_entry(runtime, config, kind):
    """Bind an entry to its actual profile before arbitration, under the host lease."""
    if runtime.network_policy is None:
        return
    linked = runtime.journal.business_binding()
    dependency = dependency_key(runtime, config)
    with runtime.database.connect(write=True) as connection:
        connection.execute(
            "INSERT INTO execution_dependency_entries VALUES (?,?,?,?) "
            "ON CONFLICT(kind,owner_id) DO UPDATE SET dependency=excluded.dependency,"
            "updated_at=excluded.updated_at",
            (kind, linked.owner_id, dependency, int(runtime.clock())),
        )


def blocking_reason(runtime, config, *, connection=None):
    if runtime.network_policy is None:
        return None
    now = int(runtime.clock())
    key = dependency_key(runtime, config)
    if connection is None:
        with runtime.database.snapshot() as snapshot:
            row = health_row(snapshot, key)
    else:
        row = health_row(connection, key)
    if row is None:
        return None
    if row["updated_at"] > now:
        return "network_clock_invalid"
    if row["blocked_reason"]:
        return "network_" + row["blocked_reason"]
    if row["cooldown_until"] > now:
        return "network_cooldown"
    return None


def require_available(runtime, config):
    reason = blocking_reason(runtime, config)
    if reason:
        raise ApiError(409, reason, "执行网络正在冷却或等待明确核对，本次不会调用模型。")


def record_failure(runtime, config, kind, source_id, evidence):
    linked = runtime.journal.business_binding()
    key = dependency_key(runtime, config)
    now = int(runtime.clock())
    with runtime.database.connect(write=True) as connection:
        old = connection.execute(
            "SELECT id,evidence FROM execution_failures WHERE kind=? AND source_id=?",
            (kind, source_id),
        ).fetchone()
        encoded = evidence.model_dump_json()
        if old is not None:
            if old["evidence"] != encoded:
                raise ValueError("Original failure evidence changed")
            return old["id"]
        previous = health_row(connection, key)
        if previous and previous["updated_at"] > now:
            raise ValueError("Dependency health clock moved backwards")
        cursor = connection.execute(
            "INSERT INTO execution_failures "
            "(kind,source_id,owner_id,dependency,category,observed_at,evidence) "
            "VALUES (?,?,?,?,?,?,?)",
            (kind, source_id, linked.owner_id, key, evidence.category, now, encoded),
        )
        count = previous["consecutive_failures"] if previous else 0
        count = min(count + 1, 1000) if evidence.category in TRANSIENT else 0
        cooldown = now + min(300, 60 * 2 ** min(count - 3, 3)) if count >= 3 else 0
        blocked = evidence.category if evidence.category in ADMINISTRATIVE else None
        if previous and previous["blocked_reason"]:
            blocked = previous["blocked_reason"]
        connection.execute(
            "INSERT INTO execution_dependency_health VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(dependency) DO UPDATE SET "
            "consecutive_failures=excluded.consecutive_failures,"
            "cooldown_until=excluded.cooldown_until,last_failure_id=excluded.last_failure_id,"
            "blocked_reason=excluded.blocked_reason,updated_at=excluded.updated_at",
            (key, linked.owner_id, count, cooldown, cursor.lastrowid, blocked, now),
        )
        return cursor.lastrowid


def record_success(runtime, config):
    if runtime.network_policy is None:
        return
    key = dependency_key(runtime, config)
    now = int(runtime.clock())
    with runtime.database.connect(write=True) as connection:
        row = health_row(connection, key)
        if row and row["updated_at"] > now:
            raise ValueError("Dependency health clock moved backwards")
        connection.execute(
            "UPDATE execution_dependency_health SET consecutive_failures=0,cooldown_until=0,"
            "blocked_reason=NULL,updated_at=? WHERE dependency=?",
            (now, key),
        )


def latest_status(connection, owner, kind, now):
    row = connection.execute(
        "SELECT f.*,h.cooldown_until,h.blocked_reason,h.updated_at,h.consecutive_failures "
        "FROM execution_failures f JOIN execution_dependency_health h "
        "ON h.dependency=f.dependency WHERE f.owner_id=? AND "
        "f.dependency=coalesce((SELECT dependency FROM execution_dependency_entries "
        "WHERE owner_id=f.owner_id AND kind=?),"
        "(SELECT dependency FROM execution_failures WHERE owner_id=f.owner_id AND kind=? "
        "ORDER BY id DESC LIMIT 1)) "
        "ORDER BY f.id DESC LIMIT 1",
        (owner, kind, kind),
    ).fetchone()
    if row is None:
        return None
    return {
        "category": row["category"],
        "failed_at": row["observed_at"],
        "consecutive_failures": row["consecutive_failures"],
        "retry_at": row["cooldown_until"] if row["cooldown_until"] > now else None,
        "blocked_reason": row["blocked_reason"],
        "clock_invalid": row["updated_at"] > now,
    }


def entry_blocked(connection, owner, kind, now):
    status = latest_status(connection, owner, kind, now)
    return bool(
        status and (status["clock_invalid"] or status["retry_at"] or status["blocked_reason"])
    )
