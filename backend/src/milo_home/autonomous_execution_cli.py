"""Explicit native activity entry; no implicit initialization, model override or timer."""

from .autonomous_recovery import recover_activity
from .autonomous_worker import AutonomousWorker
from .codex_config import NewawzConfig
from .codex_journal import PrivateJournal
from .scheduler_cli import StopRequest, stop_signals
from .work_credentials import load_credential
from .work_runtime import WorkRuntime, configured_native_runtime


def execute(database, args):
    if args.activity_action == "recover":
        if not args.confirm_stop:
            raise ValueError("Recovery requires explicit original-family stop confirmation")
        journal = PrivateJournal(args.native_home, initialize=False)
        return recover_activity(WorkRuntime(database, journal), str(args.attempt))
    if not args.execute or not 1 <= args.timeout <= 3600:
        raise ValueError("Activity requires explicit execution and a 1–3600 second timeout")
    if args.profile is None or args.credential_file is None:
        raise ValueError("Activity execution requires an explicit profile and credential file")
    config = NewawzConfig.load(args.profile)
    credential = load_credential(config, args.credential_file)
    runtime = configured_native_runtime(database, args.native_home, config)
    stop = StopRequest()
    with stop_signals(stop):
        return AutonomousWorker(runtime, config, credential, stop_requested=stop.is_set).run(
            str(args.opportunity), args.timeout
        )
