"""A v3 reply permit and later activity share one independently restorable generation."""

import time
from uuid import uuid4

import pytest
from test_autonomous_admission import activity_case as activity_case
from test_autonomous_backup import backup_case as backup_case
from test_autonomous_backup import capture
from test_autonomous_execution import execution as execution
from test_autonomous_execution import requests
from test_historical_reply import historical as historical
from test_native_reply_execution import native_reply_case as native_reply_case
from test_native_reply_execution import tick
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

from milo_home.codex_journal import PrivateJournal
from milo_home.codex_rpc import StdioRpc
from milo_home.database import CURRENT_SCHEMA_VERSION, Database
from milo_home.errors import ApiError
from milo_home.historical_reply_permits import read_permit
from milo_home.native_messages import NativeMessageStore
from milo_home.paired_backup import rehearse_generation

pytestmark = pytest.mark.parametrize("native_reply_case", [str(uuid4())], indirect=True)


@pytest.mark.parametrize("activity_state", ["completed", "needs_reconciliation"])
def test_compensation_then_activity_restore_with_permit_and_occupancy(
    historical, request, monkeypatch, private_runtime_directory, activity_state
):
    native, selection, _ = historical
    reply = tick(native, historical_reply=selection)
    assert reply["outcome"] == "succeeded"
    before = read_permit(NativeMessageStore(native[1]), permit_id=selection["permit_id"])
    reply_evidence = NativeMessageStore(native[1]).inspect(reply["run_id"])

    # Only replace the synthetic reply peer after the compensation has completed.
    case = request.getfixturevalue("backup_case")
    execution, _, home, workspace = case
    root = private_runtime_directory("milo-reply-activity-")
    case = execution, root, home, workspace
    peer, worker, _, source = execution
    if activity_state == "needs_reconciliation":
        peer[3][0] = "lost"

        def limited(*args, **kwargs):
            kwargs["deadline"] = time.monotonic() + 0.5
            return StdioRpc(*args, **kwargs)

        monkeypatch.setattr("milo_home.autonomous_process.StdioRpc", limited)
        with pytest.raises(ApiError, match="needs_reconciliation"):
            worker.run(source, 60)
    else:
        assert worker.run(source, 60)["outcome"] == "completed"
    recorded = requests(execution)
    captured = capture(case, reply_directory=native[0][0][4])
    home.rename(root / "original-home-away")
    workspace.rename(root / "original-workspace-away")
    restored = rehearse_generation(root / "archive", root / "restored", captured["manifest_sha256"])
    assert restored["file_restore_verified"] and not restored["automatic_resume"]
    assert not restored["execution_binding_verified"] and not restored["protocol_restore_verified"]

    journal = PrivateJournal(root / "restored/runtime", initialize=False, read_only=True)
    links = NativeMessageStore(journal)
    assert read_permit(links, permit_id=selection["permit_id"]) == before
    assert links.inspect(reply["run_id"]) == reply_evidence
    with links._connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 3
        assert (
            connection.execute("SELECT count(*) FROM historical_reply_permits").fetchone()[0] == 1
        )
    database = Database(root / "restored/business.sqlite3")
    with database.snapshot() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == CURRENT_SCHEMA_VERSION
        assert (
            connection.execute("SELECT state FROM autonomous_attempts").fetchone()[0]
            == activity_state
        )
        original = connection.execute(
            "SELECT status,failure_code FROM runs WHERE id=?", (selection["original_id"],)
        ).fetchone()
        assert tuple(original) == ("failed", "execution_failed")
        assert connection.execute("SELECT count(*) FROM message_reply_links").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM message_decisions").fetchone()[0] == 1
    assert bool(journal.outstanding()) == (activity_state == "needs_reconciliation")
    assert requests(execution) == recorded
