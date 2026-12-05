"""One original native opportunity, followed by exact private and authorized content delivery."""

import logging
import sqlite3

from .autonomous_admission import AutonomousAdmission
from .autonomous_choices import AutonomousChoices
from .autonomous_content import AutonomousContent
from .autonomous_execution_store import AutonomousExecutionStore
from .autonomous_files import seal_files
from .autonomous_process import AutonomousProcess
from .autonomous_protocol import protocol_proof, seal_result
from .codex_execution_policy import NativeExecutionPolicy
from .codex_rpc import DeliveryUnknown, ProtocolError, RequestRejected
from .errors import ApiError
from .execution_health import require_available
from .execution_lock import execution_lock
from .shared_billing import SharedBilling
from .work_attachment_source import prepare_owned_directories

LOGGER = logging.getLogger(__name__)


class AutonomousWorker:
    def __init__(
        self,
        runtime,
        config,
        credential,
        *,
        stop_requested=lambda: False,
        file_store=None,
        public_store=None,
        billing=None,
    ):
        self.runtime = runtime
        self.config = config
        self.credential = credential
        self.stop_requested = stop_requested
        self.billing = billing
        self.money = SharedBilling(runtime.database, runtime.clock)
        self.admission = AutonomousAdmission(runtime, billing=billing)
        self.store = AutonomousExecutionStore(runtime.database, runtime.clock)
        self.file_store = file_store
        self.public_store = public_store

    def _prepare(self):
        runtime = self.runtime
        if (
            runtime.native_policy is None
            or runtime.execution_policy is not NativeExecutionPolicy.AUTO_REVIEW
        ):
            raise ValueError("Activities require the existing native auto-review main")
        runtime.verify_execution_rules()
        require_available(runtime, self.config)
        journal = runtime.journal
        installed = journal.installation()
        journal.bind(journal.binding(), self.config, installed)
        installed.command(workspace=journal.binding().cwd)
        installed.environment(journal.path.parent, self.config, self.credential)
        if self.stop_requested():
            raise ApiError(409, "activity_stop_requested", "这次活动启动已取消。")

    def run(self, opportunity_id, seconds=3600):
        with execution_lock(self.runtime.database) as lease:
            return self.run_locked(opportunity_id, seconds, lease=lease)

    def run_locked(self, opportunity_id, seconds, *, lease, service_revision=None):
        self.runtime._identity(lease)
        self._prepare()
        if self.billing is not None:
            self.billing.prepare(self.credential)
        self.money.prepare(self.credential, self.runtime.native_policy.model)
        self.admission.money = self.money
        attempt = self.admission.reserve(
            opportunity_id,
            seconds,
            lease=lease,
            service_revision=service_revision,
            delivery={
                "private_files": self.file_store is not None,
                "public_assets": self.public_store is not None,
            },
        )
        live = AutonomousProcess(self, attempt, lease=lease)
        invalid_result = False
        try:
            if self.file_store is not None:
                self.file_store.check_workspace(self.runtime.journal.binding().cwd)
            prepare_owned_directories(
                self.runtime.journal.binding().cwd, "activities", opportunity_id
            )
            live.execute()
        except KeyboardInterrupt:
            self.store.request_internal_stop(attempt["id"])
        except ApiError as error:
            if error.code not in {"activity_stop_requested", "activity_not_active"}:
                self.store.mark_unknown(attempt["id"])
                raise
        except ValueError:
            if live.unit is None:
                return self._not_launched(attempt["id"])
            invalid_result = True
        except (ProtocolError, DeliveryUnknown, RequestRejected):
            pass  # The original journal decides delivery knowledge, not the exception class.
        except (OSError, sqlite3.Error):
            if live.unit is None:
                return self._not_launched(attempt["id"])
            self.store.mark_unknown(attempt["id"])
            raise ApiError(
                503, "needs_reconciliation", "原活动结果或执行证据待核对，不会重发。"
            ) from None
        return self._settle(live, lease, invalid_result=invalid_result)

    def _not_launched(self, attempt_id):
        # Directory preparation precedes stream/process creation. A known local
        # failure here is not an unknown native turn and must not strand occupancy.
        outcome = self.store.settle(
            attempt_id, delivery_known=True, outcome="failed", failure_reason="configuration_error"
        )
        return self.report(attempt_id, outcome)

    def _settle(self, live, lease, *, invalid_result):
        row = self.store.get(live.attempt["id"])
        if live.closed is not True:
            self.store.mark_unknown(row["id"])
            raise ApiError(503, "needs_reconciliation", "原活动停止尚未核对，占用继续保留。")
        if row["request_id"] is None:
            outcome = self.store.settle(
                row["id"], delivery_known=True, outcome="failed", failure_reason=live.failure_code
            )
            return self.report(row["id"], outcome)
        try:
            _, terminal, _ = protocol_proof(self.runtime, row)
            if terminal == "completed" and not invalid_result:
                seal_result(self.runtime, self.store, row["id"], lease=lease)
                try:
                    seal_files(
                        self.runtime,
                        row["id"],
                        self.file_store,
                        lease=lease,
                        output_policy=live.delivery.output_policy,
                    )
                except (OSError, ValueError, sqlite3.Error):
                    # Execution is known; file failure must not erase its private receipt.
                    LOGGER.warning("Activity file delivery needs reconciliation")
            outcome = {"completed": "completed", "failed": "failed", "interrupted": "cancelled"}[
                terminal
            ]
            failure = "interrupted" if terminal == "interrupted" else None
            if invalid_result:
                outcome, failure = "failed", "invalid_result"
            elif terminal == "failed":
                failure = "execution_failed"
            outcome = self.store.settle(
                row["id"], delivery_known=True, outcome=outcome, failure_reason=failure
            )
            return self.report(row["id"], outcome)
        except (OSError, sqlite3.Error, ProtocolError):
            self.store.mark_unknown(row["id"])
            raise ApiError(
                503, "needs_reconciliation", "原活动结果已保留，等待只核对或补保存，不会重跑。"
            ) from None

    def report(self, attempt_id, outcome):
        if outcome == "completed":
            AutonomousChoices(self.runtime.database, self.runtime.clock).apply(attempt_id)
            AutonomousContent(
                self.runtime.database,
                self.runtime.clock,
                private_store=self.file_store,
                public_store=self.public_store,
            ).apply(attempt_id)
        row = self.store.get(attempt_id)
        return {
            "attempt_id": attempt_id,
            "outcome": outcome,
            "turns": int(row["authorized_at"] is not None),
        }
