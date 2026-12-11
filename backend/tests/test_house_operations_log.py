"""A local outage log is audit evidence only, with original identity and times."""

import json
from uuid import uuid4

import pytest
from test_house_alert_intake import observation
from test_house_alert_queue import queued_alert as queued_alert
from test_house_operations import after
from test_house_operations import operations as operations
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_shared_billing_execution import shared_reply as shared_reply
from test_work_process import fake_units as fake_units

from milo_home.cli import main
from milo_home.house_operations_log import import_local, save_local


def test_emergency_logs_import_once_after_outage_without_repeating_actions(operations, tmp_path):
    audit, run_id, record, policy, now, store = operations
    database = audit.database.path
    metadata = database.stat()
    paths = [tmp_path / "before.json", tmp_path / "after.json"]
    for path, value in zip(paths, (record, after(record, outcome="unknown")), strict=True):
        result = save_local(
            database, metadata.st_dev, metadata.st_ino, run_id, value, path, clock=lambda: now[0]
        )
        assert result["saved"] and not result["authorizes_action"]
        assert path.stat().st_mode & 0o077 == 0
        now[0] += 1
    with audit.database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM house_operation_records").fetchone()[0] == 0
    original = now[0] - 2
    now[0] += 601
    store.receive(
        "synthetic-machine-key-for-alert-tests-only", uuid4(), observation(now[0], "normal")
    )
    with audit.database.connect(write=True) as connection:
        connection.execute("UPDATE runs SET status='failed',ended_at=?", (now[0],))
    for path in paths:
        first = import_local(audit, path)
        assert import_local(audit, path) == first
    page = audit.history(str(policy.owner_id), str(policy.conversation_id))
    assert len(page["records"]) == 2
    assert page["records"][-1]["recorded_at"] == original
    assert all(row["published_at"] == now[0] for row in page["records"])
    assert {row["origin"] for row in page["records"]} == {"local_log"}
    assert page["records"][0]["outcome"] == "unknown"


def test_local_cli_does_not_open_or_create_unavailable_database(
    operations, tmp_path, monkeypatch, capsys
):
    _, run_id, record, _, _, _ = operations
    payload = tmp_path / "record.json"
    payload.write_text(record.model_dump_json())
    payload.chmod(0o600)
    output = tmp_path / "local.json"
    unavailable = tmp_path / "unavailable.sqlite3"
    monkeypatch.setattr(
        "sys.argv",
        [
            "milo-home",
            "--database",
            str(unavailable),
            "house-ops",
            "local-record",
            "--run",
            run_id,
            "--file",
            str(payload),
            "--database-device",
            "1",
            "--database-inode",
            "2",
            "--out",
            str(output),
        ],
    )
    main()
    assert json.loads(capsys.readouterr().out)["saved"] is True
    assert not unavailable.exists()
    assert output.is_file()


def test_log_for_replaced_database_is_refused(operations, tmp_path):
    audit, run_id, record, _, now, _ = operations
    metadata = audit.database.path.stat()
    path = tmp_path / "wrong-inode.json"
    save_local(
        audit.database.path,
        metadata.st_dev,
        metadata.st_ino + 1,
        run_id,
        record,
        path,
        clock=lambda: now[0],
    )
    with pytest.raises(ValueError, match="another database identity"):
        import_local(audit, path)
