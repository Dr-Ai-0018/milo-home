"""Behavioral checks for bounded network policy, local failure and native recovery."""

import json
import sqlite3
from uuid import uuid4

import pytest
from test_native_reply_execution import native_reply_case as native_reply_case
from test_native_reply_execution import requests, tick
from test_reply_execution import latest, ready, send
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

from milo_home.codex_config import NewawzConfig
from milo_home.errors import ApiError
from milo_home.execution_health import blocking_reason, record_failure, record_success
from milo_home.native_failure import FailureEvidence
from milo_home.native_network_policy import configure, network_command
from milo_home.work_runtime import WorkRuntime


def enable(case, monkeypatch):
    old, journal, *_ = case
    database, owner, *_ = old[0]
    runtime = WorkRuntime(database, journal, lambda: old[1][0])
    configure(runtime, owner, 0, 2, 1, True)
    # Business tests use the existing stdio peer. Native CLI overrides are tested
    # separately with the real executable and a loopback HTTP provider.
    monkeypatch.setattr(
        "milo_home.native_process.network_command", lambda runtime, config, argv: argv
    )
    return WorkRuntime(database, journal, runtime.clock)


def test_policy_keeps_original_binding_and_profile_bytes(native_reply_case, monkeypatch):
    _, journal, *_ = native_reply_case
    before = journal.fingerprint(), journal.binding_record(), journal.business_binding()
    profile = (journal.path.parent / "config.toml").read_bytes()
    runtime = enable(native_reply_case, monkeypatch)
    from milo_home.execution_recovery_integrity import recovery_constraints_ok

    with runtime.database.snapshot() as connection:
        assert recovery_constraints_ok(connection)
    config = NewawzConfig.load(native_reply_case[0][0][-2])
    argv = network_command(runtime, config, ["/synthetic/codex", "app-server", "--stdio"])
    assert "features.unbounded_connection_retries=false" in argv
    assert f"model_providers.{config.provider}.request_max_retries=2" in argv
    assert f"model_providers.{config.provider}.stream_max_retries=1" in argv
    assert before == (journal.fingerprint(), journal.binding_record(), journal.business_binding())
    assert (journal.path.parent / "config.toml").read_bytes() == profile
    with pytest.raises(ApiError, match="network_policy_changed"):
        configure(runtime, runtime.journal.business_binding().owner_id, 0, 1, 1, True)
    with runtime.database.connect(write=True) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute("UPDATE native_network_policies SET revision=2")


@pytest.mark.parametrize("scenario", ["auto-reply-network-failed", "auto-reply-network-429"])
def test_known_network_failure_automatically_continues_once_in_original_thread(
    client, native_reply_case, monkeypatch, scenario
):
    runtime = enable(native_reply_case, monkeypatch)
    case = native_reply_case[0]
    native_reply_case[3][0] = scenario
    send(client, case)
    ready(case)
    assert tick(native_reply_case)["outcome"] == "failed"
    original = latest(runtime.database)
    with runtime.database.snapshot() as connection:
        assert (
            connection.execute(
                "SELECT fault_code FROM automatic_services WHERE kind='reply'"
            ).fetchone()[0]
            is None
        )
        admission = connection.execute("SELECT * FROM reply_recovery_admissions").fetchone()
        assert admission["state"] == "waiting"
    assert tick(native_reply_case)["outcome"] == "waiting_or_other_entry_first"
    case[1][0] = admission["due_at"]
    native_reply_case[3][0] = "auto-reply"
    monkeypatch.setattr("milo_home.native_reply_recovery.stop_family", lambda _: True)
    result = tick(native_reply_case)
    assert result["outcome"] == "succeeded"
    starts = [row for row in requests(native_reply_case) if row["method"] == "turn/start"]
    assert len(starts) == 2
    payload = json.loads(starts[-1]["params"]["input"][0]["text"].rsplit("\n", 1)[-1])
    assert payload["continuation_from"] == original["id"]
    assert "body" not in payload["selected"][0]
    assert starts[0]["params"]["threadId"] == starts[1]["params"]["threadId"]
    assert tick(native_reply_case)["outcome"] == "waiting_or_other_entry_first"
    with runtime.database.snapshot() as connection:
        assert (
            connection.execute("SELECT state FROM reply_recovery_admissions").fetchone()[0]
            == "completed"
        )
        assert (
            connection.execute("SELECT count(*) FROM messages WHERE role='milo'").fetchone()[0] == 1
        )
        assert connection.execute("SELECT count(*) FROM runs").fetchone()[0] == 2
        from milo_home.execution_recovery_integrity import recovery_constraints_ok

        assert recovery_constraints_ok(connection)


def test_effectful_failed_reply_is_local_and_new_message_still_runs(
    client, native_reply_case, monkeypatch
):
    runtime = enable(native_reply_case, monkeypatch)
    case = native_reply_case[0]
    native_reply_case[3][0] = "auto-reply-network-effects"
    send(client, case)
    ready(case)
    assert tick(native_reply_case)["outcome"] == "failed"
    with runtime.database.snapshot() as connection:
        assert (
            connection.execute("SELECT state FROM reply_recovery_admissions").fetchone()[0]
            == "manual"
        )
    send(client, case)
    ready(case)
    native_reply_case[3][0] = "auto-reply"
    assert tick(native_reply_case)["outcome"] == "succeeded"
    assert client.get("/api/threads").json()[0]["pending_count"] == 1
    assert len([r for r in requests(native_reply_case) if r["method"] == "turn/start"]) == 2


def test_dependency_cooldown_survives_reopen_and_success_clears_it(native_reply_case, monkeypatch):
    runtime = enable(native_reply_case, monkeypatch)
    config = NewawzConfig.load(native_reply_case[0][0][-2])
    evidence = FailureEvidence(category="transient", stream_id="a" * 32)
    for _ in range(3):
        record_failure(runtime, config, "reply", str(uuid4()), evidence)
    reopened = WorkRuntime(runtime.database, runtime.journal, runtime.clock)
    assert blocking_reason(reopened, config) == "network_cooldown"
    native_reply_case[0][1][0] += 60
    assert blocking_reason(reopened, config) is None
    record_success(reopened, config)
    with runtime.database.snapshot() as connection:
        assert (
            connection.execute(
                "SELECT consecutive_failures FROM execution_dependency_health"
            ).fetchone()[0]
            == 0
        )
        assert connection.execute("SELECT count(*) FROM execution_failures").fetchone()[0] == 3


def test_sealed_publication_retries_without_another_turn(client, native_reply_case, monkeypatch):
    runtime = enable(native_reply_case, monkeypatch)
    case = native_reply_case[0]
    send(client, case)
    ready(case)
    with runtime.database.connect(write=True) as connection:
        connection.execute(
            "CREATE TRIGGER fail_publish BEFORE INSERT ON messages WHEN NEW.role='milo' "
            "BEGIN SELECT RAISE(ABORT,'synthetic outage'); END"
        )
    with pytest.raises(ApiError, match="publication_pending"):
        tick(native_reply_case)
    before = requests(native_reply_case)
    monkeypatch.setattr("milo_home.native_reply_recovery.stop_family", lambda _: True)
    monkeypatch.setattr("milo_home.reply_publication_retry.unit_empty", lambda _: True)
    assert tick(native_reply_case)["outcome"] == "publication_pending"
    assert tick(native_reply_case)["outcome"] == "publication_wait"
    with runtime.database.connect(write=True) as connection:
        connection.execute("DROP TRIGGER fail_publish")
    case[1][0] += 30
    assert tick(native_reply_case)["outcome"] == "publication_recovered"
    assert requests(native_reply_case) == before
    with runtime.database.snapshot() as connection:
        assert (
            connection.execute(
                "SELECT fault_code FROM automatic_services WHERE kind='reply'"
            ).fetchone()[0]
            is None
        )
        assert (
            connection.execute("SELECT count(*) FROM messages WHERE role='milo'").fetchone()[0] == 1
        )


def test_failed_successor_is_exhausted_and_never_creates_a_third_turn(
    client, native_reply_case, monkeypatch
):
    runtime = enable(native_reply_case, monkeypatch)
    case = native_reply_case[0]
    native_reply_case[3][0] = "auto-reply-network-failed"
    send(client, case)
    ready(case)
    assert tick(native_reply_case)["outcome"] == "failed"
    case[1][0] += 30
    monkeypatch.setattr("milo_home.native_reply_recovery.stop_family", lambda _: True)
    assert tick(native_reply_case)["outcome"] == "failed"
    case[1][0] += 600
    assert tick(native_reply_case)["outcome"] == "waiting_or_other_entry_first"
    assert len([r for r in requests(native_reply_case) if r["method"] == "turn/start"]) == 2
    with runtime.database.snapshot() as connection:
        assert (
            connection.execute("SELECT state FROM reply_recovery_admissions").fetchone()[0]
            == "exhausted"
        )


def test_shared_profile_cooldown_excludes_peer_entry(native_reply_case, monkeypatch):
    from milo_home.execution_health import entry_blocked, register_entry

    runtime = enable(native_reply_case, monkeypatch)
    config = NewawzConfig.load(native_reply_case[0][0][-2])
    register_entry(runtime, config, "work")
    for _ in range(3):
        record_failure(
            runtime,
            config,
            "reply",
            str(uuid4()),
            FailureEvidence(category="transient", stream_id="b" * 32),
        )
    with runtime.database.snapshot() as connection:
        assert entry_blocked(
            connection, runtime.network_policy.owner_id, "work", int(runtime.clock())
        )


@pytest.mark.parametrize(
    "info,category",
    [
        ({"httpConnectionFailed": {"httpStatusCode": 401}}, "authentication"),
        ("usageLimitExceeded", "quota"),
        ("contextWindowExceeded", "configuration"),
        ({"httpConnectionFailed": {"httpStatusCode": 504}}, "transient"),
        ({"httpConnectionFailed": {"httpStatusCode": 429}}, "rate_limited"),
        ("other", "unknown"),
    ],
)
def test_typed_failures_are_classified_without_persisting_provider_prose(info, category):
    from milo_home.native_failure import classify

    assert classify({"message": "private provider detail", "codexErrorInfo": info})[0] == category


def test_unknown_acceptance_retains_occupancy_with_network_policy(
    client, native_reply_case, monkeypatch
):
    import time

    from milo_home.codex_rpc import StdioRpc

    enable(native_reply_case, monkeypatch)
    native_reply_case[3][0] = "auto-reply-lost"
    send(client, native_reply_case[0])
    ready(native_reply_case[0])

    def limited(*args, **kwargs):
        kwargs["deadline"] = time.monotonic() + 3
        return StdioRpc(*args, **kwargs)

    monkeypatch.setattr("milo_home.native_reply_process.StdioRpc", limited)
    with pytest.raises(ApiError, match="needs_reconciliation"):
        tick(native_reply_case)
    assert latest(native_reply_case[0][0][0])["status"] == "stopping"
    assert tick(native_reply_case)["outcome"] == "service_disabled_or_faulted"
    assert sum(r["method"] == "turn/start" for r in requests(native_reply_case)) == 1
    assert native_reply_case[1].outstanding()


def test_reserved_successor_survives_private_claim_crash_without_duplicate_delivery(
    client, native_reply_case, monkeypatch
):
    from milo_home.native_messages import NativeMessageStore

    runtime = enable(native_reply_case, monkeypatch)
    case = native_reply_case[0]
    native_reply_case[3][0] = "auto-reply-network-failed"
    send(client, case)
    ready(case)
    assert tick(native_reply_case)["outcome"] == "failed"
    original = latest(runtime.database)["id"]
    case[1][0] += 30
    monkeypatch.setattr("milo_home.native_reply_recovery.stop_family", lambda _: True)
    with monkeypatch.context() as patch:

        def crash(*args, **kwargs):
            raise OSError("Synthetic cross-store interruption")

        patch.setattr(NativeMessageStore, "claim", crash)
        with pytest.raises(OSError):
            tick(native_reply_case)
    result = tick(native_reply_case, continuation_from=original)
    assert result["outcome"] == "continuation_already_recorded"
    assert result["status"] == "queued"
    assert len([r for r in requests(native_reply_case) if r["method"] == "turn/start"]) == 1
    with runtime.database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM runs").fetchone()[0] == 2


@pytest.mark.parametrize(
    "scenario,category",
    [("auto-reply-network-401", "authentication"), ("auto-reply-network-quota", "quota")],
)
def test_administrative_rejection_blocks_dependency_without_automatic_replay(
    client, native_reply_case, monkeypatch, scenario, category
):
    runtime = enable(native_reply_case, monkeypatch)
    native_reply_case[3][0] = scenario
    send(client, native_reply_case[0])
    ready(native_reply_case[0])
    assert tick(native_reply_case)["outcome"] == "failed"
    assert tick(native_reply_case)["outcome"] == "service_disabled_or_faulted"
    with runtime.database.snapshot() as connection:
        assert (
            connection.execute("SELECT blocked_reason FROM execution_dependency_health").fetchone()[
                0
            ]
            == category
        )
        assert (
            connection.execute("SELECT count(*) FROM reply_recovery_admissions").fetchone()[0] == 0
        )


def test_publication_retry_limit_retains_sealed_result(client, native_reply_case, monkeypatch):
    runtime = enable(native_reply_case, monkeypatch)
    case = native_reply_case[0]
    send(client, case)
    ready(case)
    with runtime.database.connect(write=True) as connection:
        connection.execute(
            "CREATE TRIGGER fail_publish BEFORE INSERT ON messages WHEN NEW.role='milo' "
            "BEGIN SELECT RAISE(ABORT,'synthetic outage'); END"
        )
    with pytest.raises(ApiError, match="publication_pending"):
        tick(native_reply_case)
    before = requests(native_reply_case)
    monkeypatch.setattr("milo_home.native_reply_recovery.stop_family", lambda _: True)
    monkeypatch.setattr("milo_home.reply_publication_retry.unit_empty", lambda _: True)
    for delay in (0, 30, 60):
        case[1][0] += delay
        assert tick(native_reply_case)["outcome"] == "publication_pending"
    case[1][0] += 120
    assert tick(native_reply_case)["outcome"] == "publication_retries_exhausted"
    assert requests(native_reply_case) == before
    with runtime.database.snapshot() as connection:
        assert (
            connection.execute("SELECT attempts FROM reply_publication_retries").fetchone()[0] == 3
        )
        assert connection.execute("SELECT count(*) FROM reply_execution_results").fetchone()[0] == 1


def test_registration_reads_root_journal_before_database_identity_switch(
    native_reply_case, monkeypatch
):
    import os
    import pwd
    import subprocess
    import sys
    import tempfile
    from pathlib import Path

    from milo_home.database_identity import ServiceDatabase

    runtime = enable(native_reply_case, monkeypatch)
    account = pwd.getpwnam("nobody")
    directory = Path(tempfile.mkdtemp(prefix="milo-network-service-", dir="/tmp"))
    path = directory / "home.sqlite3"
    runtime.database.backup(path)
    os.chown(path, account.pw_uid, account.pw_gid)
    os.chown(directory, account.pw_uid, account.pw_gid)
    runtime.database = ServiceDatabase(path, account.pw_name)
    # The HTTP fixture has a background thread. Run the actual privilege switch
    # in an independent synchronous CLI process, as production does.
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from pathlib import Path; "
            "from milo_home.database_identity import ServiceDatabase; "
            "from milo_home.codex_journal import PrivateJournal; "
            "from milo_home.work_runtime import WorkRuntime; "
            "from milo_home.codex_config import NewawzConfig; "
            "from milo_home.execution_health import register_entry; "
            'runtime=WorkRuntime(ServiceDatabase(Path(sys.argv[1]),"nobody"), '
            "PrivateJournal(Path(sys.argv[2]),initialize=False)); "
            'register_entry(runtime,NewawzConfig.load(Path(sys.argv[3])),"reply")',
            str(path),
            str(runtime.journal.path.parent),
            str(native_reply_case[0][0][-2]),
        ],
        check=True,
    )
    assert os.geteuid() == 0 and path.stat().st_uid == account.pw_uid
    from milo_home.database import Database

    with Database(path).snapshot() as connection:
        assert (
            connection.execute("SELECT count(*) FROM execution_dependency_entries").fetchone()[0]
            == 1
        )
