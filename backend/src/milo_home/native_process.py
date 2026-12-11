"""Shared finite native process lifecycle; source-specific authorization stays with its owner."""

import os
import time

from .codex_config import private_read
from .codex_rpc import ProtocolError
from .errors import ApiError
from .execution_health import require_available
from .native_network_policy import network_command
from .work_output import OutputPolicy
from .work_stop import boot_id


class NativeProcess:
    def __init__(self, runtime, config, credential, lease, *, unit_factory, rpc_factory):
        self.runtime = runtime
        self.config = config
        self.credential = credential
        self.lease = lease
        self.unit_factory = unit_factory
        self.rpc_factory = rpc_factory
        self.unit = None
        self.rpc = None
        self.delivery = None
        self.stream_id = None
        self.environment_file = None
        self.environment_created = False
        self.failure_code = "configuration_error"
        self.closed = None

    def checkpoint(self):
        raise NotImplementedError

    def unit_name(self, reservation):
        raise NotImplementedError

    def open_stream(self):
        raise NotImplementedError

    def make_delivery(self, output_policy):
        raise NotImplementedError

    def launch_metadata(self):
        return {}

    def unconfirmed_close(self):
        raise NotImplementedError

    def _record_process(self, phase, **fields):
        self.runtime.journal.record(
            self.stream_id,
            {"kind": "process", "unit": self.unit.name, "phase": phase, **fields},
        )

    def execute(self):
        try:
            self._start()
            return self.delivery.execute()
        finally:
            if not self.close():
                self.unconfirmed_close()
                raise ApiError(
                    503, "needs_reconciliation", "原生投递或执行组停止尚未核对，占用继续保留。"
                )

    def _start(self):
        reservation = self.checkpoint()
        journal = self.runtime.journal
        installed = journal.installation()
        binding = journal.binding()
        journal.bind(binding, self.config, installed)
        require_available(self.runtime, self.config)
        command = network_command(
            self.runtime, self.config, installed.command(workspace=binding.cwd)
        )
        environment = installed.environment(journal.path.parent, self.config, self.credential)
        policy = OutputPolicy.for_runtime(self.config, self.credential, journal.path.parent)
        self.unit = self.unit_factory.from_reservation(
            unit_name=self.unit_name(reservation),
            created_at=reservation["created_at"],
            deadline_at=reservation["deadline_at"],
        )
        if journal.outstanding():
            raise ProtocolError("Previous native execution still needs reconciliation")
        self.stream_id = self.open_stream()
        self.environment_file = journal.path.parent / (self.stream_id + ".env")
        self._write_environment(environment)
        while time.monotonic() < self.unit.next_cpu:
            self.checkpoint()
            time.sleep(0.02)
        self.checkpoint()
        self._record_process(
            "launch_intent",
            native_policy=self.runtime.native_policy.summary(),
            network_policy=self.runtime.network_policy.summary()
            if self.runtime.network_policy
            else None,
            **(
                {"model_catalog": self.config.model_catalog.summary()}
                if self.config.model_catalog
                else {}
            ),
            **self.launch_metadata(),
        )
        if private_read(journal.path.parent / "config.toml") != self.config.content:
            raise ProtocolError("Native runtime configuration changed before launch")
        if self.config.model_catalog is not None:
            self.config.model_catalog.verify()
        process = self.unit.launch(command, environment_file=self.environment_file)
        self.unit.wait_ready()
        self.checkpoint()
        self._record_process(
            "ready",
            invocation=self.unit.invocation,
            main_pid=self.unit.main_pid,
            group="/" + str(self.unit.group.relative_to(self.unit.cgroup_root)),
            boot_id=boot_id(),
        )
        self.rpc = self.rpc_factory(
            process,
            deadline=self.unit.deadline,
            record=journal.recorder(self.stream_id),
            stop=self.unit.stop,
            checkpoint=self.checkpoint,
        )
        self.delivery = self.make_delivery(policy)

    def _write_environment(self, content):
        descriptor = os.open(
            self.environment_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600
        )
        self.environment_created = True
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())

    def close(self):
        if self.closed is not None:
            return self.closed
        confirmed = self.unit is None or not self.unit.launch_attempted
        evidence = True
        try:
            if not confirmed:
                confirmed = (
                    self.rpc.close() is True if self.rpc is not None else self.unit.stop() is True
                )
                if self.rpc is None and self.unit.process is not None:
                    for pipe in (
                        self.unit.process.stdin,
                        self.unit.process.stdout,
                        self.unit.process.stderr,
                    ):
                        pipe.close()
        except BaseException:
            confirmed = False
        try:
            if self.delivery is not None:
                self.delivery.stopped(confirmed)
            if self.stream_id is not None:
                self._record_process("stop_confirmed" if confirmed else "stop_unknown")
        except BaseException:
            evidence = False
        try:
            journal_closed = self.stream_id is None or self.runtime.journal.close_stream(
                self.stream_id, stop=lambda: confirmed
            )
        except BaseException:
            journal_closed = False
        try:
            if self.environment_created:
                self.environment_file.unlink(missing_ok=True)
        except OSError:
            evidence = False
        self.closed = confirmed and evidence and journal_closed
        return self.closed
