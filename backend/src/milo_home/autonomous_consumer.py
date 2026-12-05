"""One finite automatic activity check, sharing arbitration and the original native worker."""

import sqlite3
import time
from contextlib import ExitStack

from .activity_billing import BILLING_BLOCKS
from .automatic_queue import automatic_choice
from .automatic_services import entry_available
from .autonomous_pending import pending_outputs
from .autonomous_recovery import save_outputs
from .autonomous_services import AutonomousServices, require_service
from .autonomous_worker import AutonomousWorker
from .codex_rpc import ProtocolError
from .errors import ApiError
from .execution_budget import reserve_budget
from .execution_control import execution_busy, working
from .execution_health import blocking_reason as network_block
from .execution_health import register_entry
from .execution_lock import execution_lock
from .execution_outcomes import observe_outcome
from .native_failure import ADMINISTRATIVE
from .service_observation import timer_active
from .shared_billing_permits import BILLING_BLOCKS as SHARED_BILLING_BLOCKS
from .work_credentials import load_credential

NORMAL_BLOCKS = {
    "activity_paused",
    "activity_disabled",
    "activity_not_due",
    "activity_service_closed",
    "activity_service_changed",
    "activity_opportunity_taken",
    "activity_policy_changed",
    "activity_workspace_changed",
    "activity_revision_conflict",
    "run_busy",
    "work_schedule_closed",
    "daily_budget_exhausted",
    "budget_clock_rewind",
    "execution_clock_rewind",
}
NORMAL_BLOCKS |= BILLING_BLOCKS
NORMAL_BLOCKS |= SHARED_BILLING_BLOCKS


def take_next(
    runtime,
    config,
    credential_file,
    seconds,
    stop,
    *,
    file_store=None,
    public_store=None,
    billing=None,
):
    if type(seconds) is not int or not 1 <= seconds <= 3600:
        raise ValueError("Activity timeout must be 1–3600 seconds")
    services = AutonomousServices(runtime.database, runtime.clock)
    with runtime.database.snapshot() as connection:
        entry = require_service(connection)
    services.observe(timer_active=timer_active(entry["timer_unit"]))
    if not entry_available(entry, int(runtime.clock()), services.boot, caller=True):
        return {"outcome": "service_disabled_or_faulted", "turns": 0}
    with ExitStack() as stack:
        try:
            lease = stack.enter_context(execution_lock(runtime.database))
        except ApiError as error:
            if error.code != "worker_busy":
                raise
            return {"outcome": "worker_busy", "turns": 0}
        try:
            if stop.is_set():
                return {"outcome": "stop_requested", "turns": 0}
            _original(runtime, entry, lease)
            register_entry(runtime, config, "activity")
            if not _save_pending(runtime, lease, file_store, public_store):
                return {"outcome": "activity_outputs_pending", "turns": 0}
            network = network_block(runtime, config)
            if network:
                return {"outcome": network, "turns": 0}
            with runtime.database.connect(write=True) as connection:
                now = int(runtime.clock())
                require_service(connection, revision=entry["revision"], starting=True)
                if execution_busy(connection):
                    return {"outcome": "run_busy", "turns": 0}
                if not working(connection, now):
                    return {"outcome": "work_schedule_closed", "turns": 0}
                reserve_budget(connection, now, seconds, required=True)
                choice = automatic_choice(
                    connection, "activity", entry["owner_id"], now, services.boot
                )
            if choice is None or choice["kind"] != "activity":
                return {"outcome": "waiting_or_other_entry_first", "turns": 0}
            if credential_file is None:
                raise ValueError("Automatic activity requires an explicit credential file")
            credential = load_credential(config, credential_file)
            next_observation = [time.monotonic() + 15]

            def stop_requested():
                if time.monotonic() >= next_observation[0]:
                    services.observe(timer_active=timer_active(entry["timer_unit"]))
                    next_observation[0] = time.monotonic() + 15
                return stop.is_set()

            worker = AutonomousWorker(
                runtime,
                config,
                credential,
                stop_requested=stop_requested,
                file_store=file_store,
                public_store=public_store,
                billing=billing,
            )
            report = worker.run_locked(
                choice["key"], seconds, lease=lease, service_revision=entry["revision"]
            )
            _settle_outcome(worker, config, report, services)
            return {key: report[key] for key in ("outcome", "turns")}
        except ApiError as error:
            if error.code in NORMAL_BLOCKS:
                return {"outcome": error.code, "turns": 0}
            services.fault("needs_reconciliation")
            raise
        except (OSError, ValueError, sqlite3.Error, ProtocolError):
            services.fault("configuration_error")
            raise


def _original(runtime, entry, lease):
    linked = runtime.check_activity_binding(
        entry["workspace_id"], entry["workspace_revision"], lease=lease
    )
    if (
        linked.binding_id != entry["binding_id"]
        or linked.fingerprint != entry["fingerprint"]
        or runtime.native_policy.digest != entry["native_policy_digest"]
    ):
        raise ProtocolError("Activity service belongs to another original native runtime")


def _save_pending(runtime, lease, file_store, public_store):
    with runtime.database.snapshot() as connection:
        rows = pending_outputs(connection)
    for row in rows:
        save_outputs(runtime, row["id"], file_store, public_store, lease)
    with runtime.database.snapshot() as connection:
        return not pending_outputs(connection, limit=1)


def _settle_outcome(worker, config, report, services):
    runtime = worker.runtime
    evidence = None
    if runtime.network_policy is not None:
        row = worker.store.get(report["attempt_id"])
        if row["stream_id"]:
            outcome = observe_outcome(
                runtime,
                config,
                "activity",
                row["id"],
                row["stream_id"],
                succeeded=report["outcome"] == "completed",
                failure_code=row["failure_reason"],
            )
            evidence = outcome[1] if outcome else None
    if report["outcome"] in {"failed", "timed_out", "needs_reconciliation"} and (
        evidence is None or not evidence.known or evidence.category in ADMINISTRATIVE
    ):
        services.fault(
            "configuration_error"
            if evidence and evidence.category in ADMINISTRATIVE
            else "execution_failed"
            if evidence is None and report["outcome"] != "needs_reconciliation"
            else "needs_reconciliation"
        )
