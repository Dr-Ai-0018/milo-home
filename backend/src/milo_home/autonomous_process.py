"""Independent activity authorization using the shared native execution family lifecycle."""

import time

from .autonomous_delivery import AutonomousDelivery
from .codex_process import DirectUnit
from .codex_rpc import StdioRpc
from .native_process import NativeProcess


class AutonomousProcess(NativeProcess):
    def __init__(self, worker, attempt, *, lease):
        super().__init__(
            worker.runtime,
            worker.config,
            worker.credential,
            lease,
            unit_factory=DirectUnit,
            rpc_factory=StdioRpc,
        )
        self.worker = worker
        self.attempt = attempt
        self.interrupting = False

    def checkpoint(self):
        if self.interrupting:
            self.runtime._identity(self.lease)
            row = self.worker.store.get(self.attempt["id"])
        else:
            if self.worker.stop_requested():
                self.worker.store.request_internal_stop(self.attempt["id"])
            row = self.worker.admission.checkpoint(self.attempt["id"], lease=self.lease)
        if self.unit is not None:
            self.unit.checkpoint()
        return row

    def unit_name(self, reservation):
        return reservation["unit_name"]

    def open_stream(self):
        self.worker.admission.identity(self.attempt, lease=self.lease)
        return self.runtime.journal.open_stream(
            self.attempt["unit_name"],
            stream=self.attempt["stream_id"],
            binding=self.runtime.journal.business_binding(),
        )

    def launch_metadata(self):
        return {"activity_attempt_id": self.attempt["id"]}

    def _authorize(self, input_id):
        self.checkpoint()
        if not self.unit.ready():
            return False
        allowed = self.worker.admission.authorize(self.attempt["id"], input_id, lease=self.lease)
        if allowed:
            self.failure_code = "execution_failed"
        return allowed

    def make_delivery(self, output_policy):
        return AutonomousDelivery(
            self.runtime,
            self.worker.admission,
            self.worker.store,
            self.attempt,
            self.rpc,
            lease=self.lease,
            authorize=self._authorize,
            output_policy=output_policy,
        )

    def unconfirmed_close(self):
        self.worker.store.mark_unknown(self.attempt["id"])

    def close(self):
        # A stop request first tries the matching native interrupt. An ACK alone
        # is insufficient; settlement still requires the original terminal event.
        if (
            self.closed is None
            and self.delivery is not None
            and self.rpc is not None
            and not self.rpc.broken
            and self.delivery.conversation.turn_id is not None
            and self.delivery.conversation.terminal is None
        ):
            self.interrupting = True
            try:
                conversation = self.delivery.conversation
                self.rpc.request(
                    "turn/interrupt",
                    {
                        "threadId": self.attempt["native_thread_id"],
                        "turnId": conversation.turn_id,
                    },
                    timeout=2,
                )
                end = min(self.unit.deadline, time.monotonic() + 2)
                while conversation.terminal is None and time.monotonic() < end:
                    self.rpc.pump(until=end)
            except Exception:
                pass
            finally:
                self.interrupting = False
        return super().close()
