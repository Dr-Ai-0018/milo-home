"""Explicit native activity entry; no implicit initialization, model override or timer."""

from .activity_billing import configured_activity_runtime
from .autonomous_consumer import take_next
from .autonomous_recovery import recover_activity
from .autonomous_services import AutonomousServices
from .autonomous_worker import AutonomousWorker
from .codex_journal import PrivateJournal
from .codex_rpc import ProtocolError
from .config import PublicAssetSettings, WorkAttachmentSettings
from .public_asset_store import PublicAssetStore
from .scheduler_cli import StopRequest, stop_signals
from .work_attachment_store import AttachmentStore
from .work_credentials import load_credential
from .work_runtime import WorkRuntime


def execute(database, args):
    settings = WorkAttachmentSettings.from_env()
    store = (
        AttachmentStore(
            settings.root,
            max_bytes=settings.max_bytes,
            owner=getattr(database, "uid", None),
            namespace="activities",
        )
        if settings
        else None
    )
    assets = PublicAssetSettings.from_env()
    public_store = (
        PublicAssetStore(
            assets.root, max_bytes=assets.max_bytes, owner=getattr(database, "uid", None)
        )
        if assets
        else None
    )
    if args.activity_action == "recover":
        if not args.confirm_stop:
            raise ValueError("Recovery requires explicit original-family stop confirmation")
        journal = PrivateJournal(args.native_home, initialize=False)
        return recover_activity(
            WorkRuntime(database, journal),
            str(args.attempt),
            file_store=store,
            public_store=public_store,
        )
    if not args.execute or not 1 <= args.timeout <= 3600:
        raise ValueError("Activity requires explicit execution and a 1–3600 second timeout")
    try:
        if args.profile is None or args.credential_file is None:
            raise ValueError("Activity execution requires an explicit profile and credential file")
        config, runtime, billing = configured_activity_runtime(database, args)
    except (OSError, ValueError, ProtocolError):
        if args.activity_action == "take-next":
            AutonomousServices(database).fault("configuration_error")
        raise
    stop = StopRequest()
    with stop_signals(stop):
        if args.activity_action == "take-next":
            return take_next(
                runtime,
                config,
                args.credential_file,
                args.timeout,
                stop,
                file_store=store,
                public_store=public_store,
                billing=billing,
            )
        credential = load_credential(config, args.credential_file)
        return AutonomousWorker(
            runtime,
            config,
            credential,
            stop_requested=stop.is_set,
            file_store=store,
            public_store=public_store,
            billing=billing,
        ).run(str(args.opportunity), args.timeout)
