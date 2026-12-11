"""Versioned transport overrides beside an unchanged native conversation identity."""

import hashlib
import json

from pydantic import BaseModel, ConfigDict, Field

from .codex_rpc import ProtocolError
from .errors import ApiError
from .execution_control import execution_busy


class NetworkPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    binding_id: str
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    owner_id: str
    revision: int = Field(ge=1)
    request_retries: int = Field(ge=0, le=3)
    stream_retries: int = Field(ge=0, le=2)
    automatic_replies: bool = True
    created_at: int = Field(ge=0)

    def encoded(self):
        return json.dumps(self.model_dump(), sort_keys=True, ensure_ascii=False)

    @property
    def digest(self):
        return hashlib.sha256(self.encoded().encode()).hexdigest()

    def arguments(self, provider):
        return [
            "-c",
            f"model_providers.{provider}.request_max_retries={self.request_retries}",
            "-c",
            f"model_providers.{provider}.stream_max_retries={self.stream_retries}",
            "-c",
            "features.unbounded_connection_retries=false",
        ]

    def summary(self):
        return {
            "revision": self.revision,
            "digest": self.digest,
            "request_retries": self.request_retries,
            "stream_retries": self.stream_retries,
            "unbounded_connection_retries": False,
            "automatic_replies": self.automatic_replies,
        }


def read_policy(database, binding):
    if binding is None:
        return None
    with database.snapshot() as connection:
        if connection.execute("PRAGMA user_version").fetchone()[0] < 42:
            return None
        row = connection.execute(
            "SELECT * FROM native_network_policies WHERE binding_id=? "
            "ORDER BY revision DESC LIMIT 1",
            (binding.binding_id,),
        ).fetchone()
    if row is None:
        return None
    policy = NetworkPolicy.model_validate_json(row["body"])
    if (
        policy.encoded() != row["body"]
        or policy.digest != row["digest"]
        or policy.revision != row["revision"]
        or policy.created_at != row["created_at"]
        or policy.owner_id != binding.owner_id
        or policy.fingerprint != binding.fingerprint
        or policy.binding_id != binding.binding_id
        or row["owner_id"] != policy.owner_id
        or row["fingerprint"] != policy.fingerprint
    ):
        raise ProtocolError("Network policy belongs to another original binding")
    return policy


def configure(runtime, owner, expected, request_retries, stream_retries, automatic_replies):
    from .execution_lock import execution_lock

    with execution_lock(runtime.database) as lease:
        linked = runtime.journal.business_binding()
        if linked is None or linked.owner_id != owner:
            raise ProtocolError("Network policy requires the original owner binding")
        runtime.check_session_binding(owner, linked.session_id, lease=lease)
        previous = read_policy(runtime.database, linked)
        if expected != (previous.revision if previous else 0):
            raise ApiError(409, "network_policy_changed", "网络政策已变化，请重读后再修改。")
        now = int(runtime.clock())
        if previous and now < previous.created_at:
            raise ProtocolError("Network policy clock moved backwards")
        policy = NetworkPolicy(
            binding_id=linked.binding_id,
            fingerprint=linked.fingerprint,
            owner_id=owner,
            revision=expected + 1,
            request_retries=request_retries,
            stream_retries=stream_retries,
            automatic_replies=automatic_replies,
            created_at=now,
        )
        with runtime.database.connect(write=True) as connection:
            if execution_busy(connection):
                raise ApiError(409, "run_busy", "原轮尚未结束，不能修改网络政策。")
            connection.execute(
                "INSERT INTO native_network_policies VALUES (?,?,?,?,?,?,?)",
                (
                    linked.binding_id,
                    policy.revision,
                    owner,
                    linked.fingerprint,
                    policy.encoded(),
                    policy.digest,
                    now,
                ),
            )
        lease.verify()
        return policy


def network_command(runtime, config, command):
    policy = runtime.network_policy
    startup = runtime.execution_policy.startup_arguments()
    if config.model_catalog is not None:
        if not startup:
            raise ProtocolError("An explicit reviewer catalogue requires native auto-review")
        startup += config.model_catalog.arguments()
    if policy is None:
        return [*command, *startup]
    if command[-2:] != ["app-server", "--stdio"]:
        raise ProtocolError("Network overrides require the registered native command")
    return [*command[:-2], *policy.arguments(config.provider), *startup, *command[-2:]]


def dependency_key(runtime, config):
    linked = runtime.journal.business_binding()
    if linked is None:
        raise ProtocolError("Network health requires the original native binding")
    # The normalized profile contains only routing, environment-variable identity,
    # model and policy settings, never the credential itself.
    value = (linked.binding_id, config.digest, runtime.conversation_binding().model)
    if config.model_catalog is not None:
        value += (config.model_catalog.sha256,)
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()
