"""Deliver one saved activity source to the registered native thread exactly once."""

import hashlib

from .autonomous_protocol import final_result, scope
from .autonomous_turn_result import request_result_schema
from .codex_app_server import MainConversation
from .codex_rpc import ProtocolError


class AutonomousDelivery:
    def __init__(self, runtime, admission, store, attempt, rpc, *, lease, authorize, output_policy):
        self.runtime = runtime
        self.admission = admission
        self.store = store
        self.attempt = attempt
        self.rpc = rpc
        self.lease = lease
        self.output_policy = output_policy
        self.sent = False
        self.authorized = False
        self.authorize = authorize
        self.request_id = None
        rpc.record = self.record
        self.conversation = MainConversation(
            rpc,
            runtime.conversation_binding(),
            authorize_turn=self._authorize,
            input_limit=65536,
            execution_policy=runtime.execution_policy,
        )

    def _authorize(self, input_id):
        if self.authorized or input_id != self.attempt["input_id"]:
            return False
        self.authorized = self.authorize(input_id)
        return self.authorized

    def record(self, event):
        self.runtime._identity(self.lease)
        if event["kind"] == "intent":
            request = event["request"]
            method = request["method"]
            if method not in {"initialize", "thread/resume", "turn/start", "turn/interrupt"}:
                raise ProtocolError("Activity cannot replace history or steer another turn")
            if method == "turn/start":
                params = request["params"]
                if (
                    not self.authorized
                    or self.sent
                    or params.get("threadId") != self.attempt["native_thread_id"]
                    or params.get("clientUserMessageId") != self.attempt["input_id"]
                    or params.get("input") != [{"type": "text", "text": self.attempt["input_text"]}]
                    or params.get("outputSchema")
                    != request_result_schema(self.attempt["result_version"])
                ):
                    raise ProtocolError("Activity send differs from the frozen original input")
                self.store.fact(self.attempt["id"], request_id=request["id"])
                self.request_id = request["id"]
                self.sent = True
                event = event | {"activity": scope(self.attempt)}
            elif method == "turn/interrupt":
                row = self.store.get(self.attempt["id"])
                if (
                    request["params"].get("threadId") != row["native_thread_id"]
                    or request["params"].get("turnId") != row["accepted_turn_id"]
                ):
                    raise ProtocolError("Activity interrupt differs from its original turn")
        if event["kind"] == "response" and event["id"] == self.request_id:
            turn_id = event["response"].get("result", {}).get("turn", {}).get("id")
            if isinstance(turn_id, str) and turn_id:
                self.store.fact(self.attempt["id"], accepted_turn_id=turn_id)
        if (
            event["kind"] == "notification"
            and event.get("message", {}).get("method") == "turn/completed"
        ):
            params = event["message"].get("params", {})
            row = self.store.get(self.attempt["id"])
            turn = params.get("turn", {})
            if (
                params.get("threadId") != row["native_thread_id"]
                or self.conversation.turn_id is None
                or turn.get("id") != self.conversation.turn_id
            ):
                raise ProtocolError("Activity received another native turn completion")
            observed = (
                row["terminal_at"] if row["terminal_at"] is not None else int(self.runtime.clock())
            )
            self.store.fact(self.attempt["id"], terminal=turn["status"], terminal_at=observed)
            event = event | {"activity_observed_at": observed}
        self.runtime.journal.record(self.attempt["stream_id"], event)

    def execute(self):
        self.conversation.resume()
        self.conversation.start(
            self.attempt["input_text"],
            input_id=self.attempt["input_id"],
            output_schema=request_result_schema(self.attempt["result_version"]),
        )
        self.conversation.wait()
        result = final_result(
            self.runtime,
            self.store.get(self.attempt["id"]),
            closed=False,
            output_policy=self.output_policy,
        )
        if result is not None:
            self.store.fact(
                self.attempt["id"],
                validated_result_digest=hashlib.sha256(
                    result.model_dump_json().encode()
                ).hexdigest(),
            )
        return result

    def stopped(self, confirmed):
        if confirmed and self.store.get(self.attempt["id"])["stop_confirmed_at"] is None:
            self.store.fact(self.attempt["id"], stop_confirmed_at=int(self.runtime.clock()))
