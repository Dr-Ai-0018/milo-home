"""An audit survives retries, recovery and account-bound website reads without actions."""

import json
from uuid import uuid4

import pytest
from test_house_alert_intake import SECRET, observation
from test_house_alert_queue import queued_alert as queued_alert
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_shared_billing_execution import shared_reply as shared_reply
from test_work_process import fake_units as fake_units

from milo_home.cli import main
from milo_home.errors import ApiError
from milo_home.house_operations import HouseOperations, require_complete
from milo_home.house_operations_integrity import constraints_ok
from milo_home.house_operations_models import OperationRecord


@pytest.fixture
def operations(queued_alert):
    _, store, policy, now, dispatch, receipt = queued_alert
    ticket = dispatch.reserve(300)
    with store.database.connect(write=True) as connection:
        connection.execute("UPDATE runs SET status='running' WHERE id=?", (ticket.run_id,))
    record = OperationRecord(
        action_id=uuid4(),
        event_id=receipt["event_id"],
        phase="before",
        action="restart",
        target={
            "kind": "unit",
            "name": "synthetic-worker.service",
            "identity": "synthetic-unit-v1",
        },
        summary="准备重启独立合成服务",
        evidence="已核对现场为合成对象，无真实进程",
        authorization="合成验证，仅写记录，不执行动作",
        rollback="无服务变更，不需要回退",
        outcome="planned",
    )
    audit = HouseOperations(store.database, clock=lambda: now[0])
    return audit, ticket.run_id, record, policy, now, store


def after(record, **changes):
    return record.model_copy(
        update={
            "phase": "after",
            "outcome": "succeeded",
            **changes,
        }
    )


def test_records_are_idempotent_scoped_and_readable_only_by_owner(operations, client):
    audit, run_id, record, policy, _, _ = operations
    first = audit.record(run_id, record)
    assert audit.record(run_id, record) == first
    audit.record(run_id, after(record))
    with pytest.raises(ApiError, match="house_ops_conflict"):
        audit.record(run_id, record.model_copy(update={"summary": "变化"}))
    with pytest.raises(ApiError, match="house_ops_scope_changed"):
        audit.record(uuid4(), record.model_copy(update={"action_id": uuid4()}))
    url = f"/api/conversations/{policy.conversation_id}/operations?limit=1"
    response = client.get(url)
    assert response.status_code == 200
    page = response.json()
    assert page["has_more"] and len(page["records"]) == 1
    assert page["records"][0]["author"] == "米洛"
    assert page["records"][0]["phase"] == "after"
    assert client.get(url + f"&before={page['next_before']}").json()["records"][0]["phase"] == (
        "before"
    )
    with pytest.raises(ApiError, match="conversation_not_found"):
        audit.history(str(uuid4()), str(policy.conversation_id))
    client.cookies.clear()
    assert client.get(url).status_code == 401
    assert (
        client.post(url, headers={"Authorization": "Bearer " + SECRET}, json={}).status_code == 405
    )


def test_after_requires_original_before_and_identity_even_after_recovery(operations):
    audit, run_id, record, _, now, store = operations
    with pytest.raises(ApiError, match="house_ops_before_missing"):
        audit.record(run_id, after(record))
    audit.record(run_id, record)
    now[0] += 601
    store.receive(SECRET, uuid4(), observation(now[0], "normal"))
    with audit.database.connect(write=True) as connection:
        connection.execute("UPDATE runs SET status='failed',ended_at=?", (now[0],))
    with pytest.raises(ApiError, match="house_ops_scope_changed"):
        audit.record(
            run_id, after(record, target=record.target.model_copy(update={"identity": "other"}))
        )
    result = audit.record(run_id, after(record, outcome="unknown"))
    assert audit.record(run_id, after(record, outcome="unknown")) == result
    with audit.database.snapshot() as connection:
        assert constraints_ok(connection)


def test_restart_attempt_is_consumed_even_if_failed_or_unknown(operations):
    audit, run_id, record, _, _, _ = operations
    audit.record(run_id, record)
    audit.record(run_id, after(record, outcome="unknown"))
    new = record.model_copy(update={"action_id": uuid4()})
    with pytest.raises(ApiError, match="house_ops_restart_used"):
        audit.record(run_id, new)
    with pytest.raises(ValueError):
        OperationRecord.model_validate(
            {
                **record.model_dump(),
                "target": {
                    "kind": "unit",
                    "name": "synthetic-*.service",
                    "identity": "synthetic",
                },
            }
        )


def test_stopped_or_recovered_run_refuses_new_action_and_keeps_unknown_visible(operations):
    audit, run_id, record, _, now, store = operations
    audit.record(run_id, record)
    with audit.database.snapshot() as connection:
        with pytest.raises(ValueError, match="no confirmed result"):
            require_complete(connection, run_id)
    now[0] += 1
    store.receive(SECRET, uuid4(), observation(now[0], "normal"))
    with pytest.raises(ApiError, match="house_ops_not_live"):
        audit.record(
            run_id,
            record.model_copy(
                update={
                    "action_id": uuid4(),
                    "action": "other",
                }
            ),
        )
    audit.record(
        run_id,
        record.model_copy(
            update={
                "action_id": uuid4(),
                "action": "observe",
                "phase": "note",
                "outcome": "no_action",
            }
        ),
    )


def test_record_cli_enters_without_implicit_migration_or_execution(
    operations, monkeypatch, tmp_path, capsys
):
    audit, run_id, record, _, _, _ = operations
    path = tmp_path / "operation.json"
    path.write_text(record.model_dump_json())
    path.chmod(0o600)
    monkeypatch.setattr("milo_home.house_operations_cli.HouseOperations", lambda _: audit)
    monkeypatch.setattr(
        "sys.argv",
        [
            "milo-home",
            "--database",
            str(audit.database.path),
            "house-ops",
            "record",
            "--run",
            run_id,
            "--file",
            str(path),
        ],
    )
    main()
    assert json.loads(capsys.readouterr().out)["phase"] == "before"
    with audit.database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM house_operation_records").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM messages").fetchone()[0] == 0
