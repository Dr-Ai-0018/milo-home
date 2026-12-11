"""Ordinary reply authorization adapted to the shared native process lifecycle."""

import time

from .codex_process import DirectUnit
from .codex_rpc import ProtocolError, StdioRpc
from .errors import ApiError
from .execution_pulse import PULSE_INTERVAL
from .native_process import NativeProcess
from .native_reply_delivery import NativeReplyDelivery
from .native_reply_route import save_native_route
from .shared_billing_permits import BILLING_BLOCKS
from .worker import validate_unit


class NativeReplyProcess(NativeProcess):
    def __init__(self, worker, run_id, ticket, *, lease):
        super().__init__(
            worker.native_runtime,
            worker.config,
            worker.credential,
            lease,
            unit_factory=DirectUnit,
            rpc_factory=StdioRpc,
        )
        self.worker = worker
        self.store = worker.store
        self.owner = worker.owner
        self.run_id = run_id
        self.ticket = ticket
        self.pulse = None
        self.next_pulse = 0
        self.access = None

    def checkpoint(self):
        run = self.store.checkpoint(self.run_id)
        self.runtime.verify_execution_rules()
        linked = self.runtime.journal.business_binding()
        if linked is None:
            raise ProtocolError("Native main business binding is missing")
        checked = self.runtime.check_session_binding(
            self.owner, linked.session_id, lease=self.lease
        )
        if self.access is not None and self.access != checked:
            raise ProtocolError("Native reply authority changed during execution")
        self.access = checked
        if run["stop_reason"] or run["status"] not in {"queued", "running"}:
            raise ApiError(409, "reply_stop_requested", "本轮回信已经请求停止。")
        if self.unit is not None:
            self.unit.checkpoint()
        now = time.monotonic()
        if self.pulse and now >= self.next_pulse:
            if not self.store.heartbeat(self.run_id, self.pulse):
                raise ProtocolError("Native reply heartbeat is no longer valid")
            self.next_pulse = now + PULSE_INTERVAL
        return run

    def _authorize(self):
        self.checkpoint()
        if self.pulse is not None or not self.unit.ready():
            return False
        try:
            self.worker.money.refresh_admission("reply", self.run_id)
        except ApiError as error:
            if error.code not in BILLING_BLOCKS:
                raise
            self.worker.dispatch.authorize_launch(self.ticket, authorize=lambda *_: False)
            self.checkpoint()
            return False
        if not self.worker._authorize_run(self.run_id, self.ticket):
            # Known gate closures already request a stop in the transaction.
            # Use that controlled exit only after rechecking the saved run;
            # unexplained authorization failures remain protocol faults.
            self.checkpoint()
            return False
        self.pulse = self.store.started(self.run_id)
        if not self.pulse:
            return False
        self.failure_code = "execution_failed"
        self.next_pulse = time.monotonic() + PULSE_INTERVAL
        self.checkpoint()
        return True

    def unit_name(self, reservation):
        return validate_unit(reservation) + ".service"

    def open_stream(self):
        save_native_route(self.worker._base(self.run_id), self.runtime, self.owner, self.run_id)
        return self.runtime.journal.open_stream(self.unit.name)

    def launch_metadata(self):
        return {"reply_run_id": self.run_id}

    def make_delivery(self, output_policy):
        return NativeReplyDelivery(
            self.runtime,
            self.owner,
            self.run_id,
            self.store,
            self.rpc,
            self.stream_id,
            lease=self.lease,
            authorize=self._authorize,
            output_policy=output_policy,
        )

    def unconfirmed_close(self):
        self.store.stop(self.run_id, "interrupted")
