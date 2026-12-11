"""Reuse ordinary reply selection/publication while executing in the registered native main."""

import sqlite3

from .automatic_queue import automatic_choice
from .codex_rpc import DeliveryUnknown, ProtocolError, RequestRejected
from .errors import ApiError
from .execution_health import blocking_reason, register_entry
from .execution_outcomes import observe_outcome
from .house_alert_outcomes import isolated_failure
from .journal_capacity import can_admit
from .management_lease import current_boot
from .native_failure import ADMINISTRATIVE
from .native_messages import NativeMessageStore
from .native_reply_process import NativeReplyProcess
from .native_reply_results import seal_native_result
from .reply_receipts import publish_receipt
from .reply_recovery_queue import arm_recovery, settle_closed, settle_successor
from .reply_worker import ReplyWorker
from .work_runtime import configured_native_runtime


class NativeReplyWorker(ReplyWorker):
    def __init__(self, *args, native_home, model=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.dispatch.include_revisits = True
        self.native_runtime = configured_native_runtime(
            self.database,
            native_home,
            self.config,
            model=model,
            clock=self.store.clock,
        )

    def _admission_blocker(self, *, lease):
        lease.verify()
        money = super()._admission_blocker(lease=lease)
        if money:
            return money
        register_entry(self.native_runtime, self.config, "reply")
        settle_closed(self.database)
        network = blocking_reason(self.native_runtime, self.config)
        if network:
            return network
        journal = self.native_runtime.journal
        if (
            not can_admit(journal.capacity())
            or not NativeMessageStore(journal).capacity()["has_capacity"]
        ):
            return "native_storage_capacity"
        return None

    def _take_recovery(self, timeout, *, lease):
        if self.native_runtime.network_policy is None:
            return None
        with self.database.connect(write=True) as connection:
            choice = automatic_choice(
                connection, "reply", self.owner, int(self.store.clock()), current_boot()
            )
        if not choice or choice["kind"] != "reply" or not choice["key"].startswith("recovery:"):
            return None
        from .native_reply_continuation import continue_locked

        return continue_locked(
            self, choice["key"].removeprefix("recovery:"), timeout, lease, automatic=True
        )

    def _retry_publication(self, services, *, lease):
        if self.native_runtime.network_policy is None:
            return None
        with self.database.snapshot() as connection:
            entry = connection.execute(
                "SELECT * FROM automatic_services WHERE kind='reply' AND owner_id=?",
                (self.owner,),
            ).fetchone()
        if entry and entry["enabled"] and entry["fault_code"] in {None, "publication_pending"}:
            from .reply_publication_retry import retry_sealed

            return retry_sealed(self, services, lease)
        return None

    def _settle_service(self, run, services, *, lease):
        runtime = self.native_runtime
        if isolated_failure(runtime, run):
            return
        if runtime.network_policy is None:
            return super()._settle_service(run, services, lease=lease)
        streams = runtime.journal.list_streams(unit=run["unit_name"] + ".service")
        if len(streams) != 1:
            return super()._settle_service(run, services, lease=lease)
        result = observe_outcome(
            runtime,
            self.config,
            "reply",
            run["id"],
            streams[0]["stream"]["id"],
            succeeded=run["status"] == "succeeded",
            failure_code=run["failure_code"],
        )
        settle_successor(self.database, run)
        if result is None or run["status"] == "cancelled":
            return
        failure_id, evidence = result
        if not evidence.known:
            services.fault("reply", self.owner, "needs_reconciliation")
        elif evidence.category in ADMINISTRATIVE:
            services.fault("reply", self.owner, "configuration_error")
        else:
            arm_recovery(self, run, failure_id, evidence)

    def _execute(self, run_id, ticket=None, *, lease):
        if ticket is None or ticket.run_id != run_id:
            raise ProtocolError("Native ordinary replies require their original dispatch ticket")
        if not self._reserve_money(run_id, lease=lease):
            return self.store.get(run_id)
        live = NativeReplyProcess(self, run_id, ticket, lease=lease)
        result = None
        try:
            result = live.execute()
            if result is not None:
                self.store.checkpoint(run_id)
                if seal_native_result(
                    self.native_runtime, live.delivery.scope, result, lease=lease
                ):
                    try:
                        if publish_receipt(
                            self.database, self.owner, run_id, clock=self.store.clock
                        ):
                            return self.store.get(run_id)
                    except (OSError, ValueError, sqlite3.Error):
                        raise ApiError(
                            503, "publication_pending", "结果已经确认，等待仅补发布。"
                        ) from None
        except KeyboardInterrupt:
            self.store.stop(run_id, "cancelled")
        except ApiError as error:
            if error.code != "reply_stop_requested":
                raise
        except (OSError, sqlite3.Error, ProtocolError, DeliveryUnknown, RequestRejected):
            if live.closed is not True:
                self.store.stop(run_id, "interrupted")
            raise ApiError(
                503, "needs_reconciliation", "原生协议或持久化故障，保留证据等待核对。"
            ) from None
        except ValueError:
            if live.closed is not True:
                self.store.stop(run_id, "interrupted")
                raise ApiError(
                    503, "needs_reconciliation", "原生回信仍待核对，不会重投。"
                ) from None
        failed_output = (
            live.delivery is not None and live.delivery.conversation.terminal == "completed"
        )
        failure = "invalid_result" if failed_output or result is not None else live.failure_code
        self.store.finish_failed(run_id, failure)
        return self.store.get(run_id)
