"""Explicit original content copies, atomic lifecycle and save-only reconciliation."""

import sqlite3
from uuid import uuid4

import pytest
from test_autonomous_admission import activity_case as activity_case
from test_autonomous_choices import sealed as sealed
from test_native_reply_execution import native_reply_case as native_reply_case
from test_reply_readiness import preparation as preparation
from test_work_process import fake_units as fake_units

from milo_home.autonomous_choices import AutonomousChoices
from milo_home.autonomous_content import AutonomousContent
from milo_home.autonomous_content_context import content_context
from milo_home.autonomous_inputs import AutonomousPolicyInput
from milo_home.autonomous_pending import pending_outputs
from milo_home.public_notes import PublicNotes


def action(identity, operation="draft", *, version=0, revision=1, **changes):
    return {
        "action_id": str(uuid4()),
        "kind": "note",
        "operation": operation,
        "content_id": identity,
        "expected_version": version,
        "revision": revision,
        "note": {
            "title": "独立公开副本",
            "summary": "合成摘要",
            "body": "自选的公开文字",
            "content_date": "2026-11-23",
        }
        if operation == "draft"
        else None,
        "work": None,
        "file_ids": [],
        **changes,
    }


def apply(sealed, actions):
    case, runtime, policy, _, attempt, save = sealed
    save(actions=actions)
    policy.set_access(case[0][0][1], True)
    AutonomousChoices(runtime.database, runtime.clock).apply(attempt["id"])
    service = AutonomousContent(runtime.database, runtime.clock)
    service.apply(attempt["id"])
    return service, attempt["id"]


def rows(service):
    with service.database.snapshot() as connection:
        return [
            dict(row)
            for row in connection.execute("SELECT * FROM autonomous_content_actions ORDER BY rowid")
        ]


def test_default_private_scope_saves_draft_but_never_publishes_or_faults_receipt(sealed, client):
    identity = str(uuid4())
    service, attempt = apply(sealed, [action(identity), action(identity, "publish", version=1)])
    assert [row["state"] for row in rows(service)] == ["draft", "failed"]
    assert rows(service)[1]["reason"] == "activity_publication_denied"
    assert client.get(f"/api/notes/{identity}").status_code == 404
    assert client.get(f"/api/activity-attempts/{attempt}/receipt").json()["state"] == "available"
    assert [
        item["state"]
        for item in client.get(f"/api/activity-attempts/{attempt}/publications").json()[
            "publications"
        ]
    ] == ["draft", "failed"]
    with service.database.snapshot() as connection:
        assert not pending_outputs(connection)


@pytest.mark.parametrize("activity_case", ["publish"], indirect=True)
def test_draft_publish_withdraw_each_save_once_and_original_retry_never_resurrects(sealed, client):
    identity = str(uuid4())
    commands = [
        action(identity),
        action(identity, "publish", version=1),
        action(identity, "withdraw", version=2),
    ]
    service, attempt = apply(sealed, commands)
    assert [row["state"] for row in rows(service)] == ["draft", "published", "withdrawn"]
    notes = PublicNotes(service.database)
    assert notes.show(identity)["version"] == 3
    assert client.get(f"/api/notes/{identity}").status_code == 404
    service.apply(attempt)
    assert notes.show(identity)["version"] == 3 and len(rows(service)) == 3
    views = client.get(f"/api/activity-attempts/{attempt}/publications").json()["publications"]
    assert all(item["state"] == "withdrawn" for item in views)


@pytest.mark.parametrize("activity_case", ["publish"], indirect=True)
def test_later_admin_revision_and_withdrawal_win_over_old_publish_retry(sealed, client):
    identity = str(uuid4())
    service, attempt = apply(sealed, [action(identity), action(identity, "publish", version=1)])
    assert client.get(f"/api/notes/{identity}").status_code == 200
    notes = PublicNotes(service.database)
    notes.withdraw(identity, 2)
    service.apply(attempt)
    assert client.get(f"/api/notes/{identity}").status_code == 404
    assert all(
        item["state"] == "withdrawn"
        for item in client.get(f"/api/activity-attempts/{attempt}/publications").json()[
            "publications"
        ]
    )


@pytest.mark.parametrize("activity_case", ["publish"], indirect=True)
def test_new_private_draft_is_distinct_from_the_still_published_older_revision(sealed, client):
    identity = str(uuid4())
    newer = action(identity, version=2, revision=2)
    newer["note"]["body"] = "还没决定公开的新草稿"
    _, attempt = apply(sealed, [action(identity), action(identity, "publish", version=1), newer])
    assert client.get(f"/api/notes/{identity}").json()["body"] == "自选的公开文字"
    views = client.get(f"/api/activity-attempts/{attempt}/publications").json()["publications"]
    assert [item["state"] for item in views] == ["published", "published", "draft"]


@pytest.mark.parametrize("activity_case", ["publish"], indirect=True)
def test_optimistic_version_and_content_ownership_prevent_unrelated_mutation(sealed, client):
    unrelated, own = str(uuid4()), str(uuid4())
    notes = PublicNotes(sealed[1].database, clock=sealed[1].clock)
    notes.create(unrelated, action(unrelated)["note"])
    notes.publish(unrelated, 1)
    commands = [
        action(unrelated, "withdraw", version=2),
        action(own),
        action(own, "publish", version=99),
    ]
    service, _ = apply(sealed, commands)
    assert [r["state"] for r in rows(service)] == ["failed", "draft", "failed"]
    assert client.get(f"/api/notes/{unrelated}").status_code == 200
    assert client.get(f"/api/notes/{own}").status_code == 404


def test_policy_revision_does_not_publish_late_result_or_expose_private_history(sealed, client):
    _, runtime, policy, _, attempt, save = sealed
    identity = str(uuid4())
    save(actions=[action(identity)])
    policy.configure(AutonomousPolicyInput(purpose="后来关闭"), 1)
    AutonomousChoices(runtime.database, runtime.clock).apply(attempt["id"])
    service = AutonomousContent(runtime.database, runtime.clock)
    service.apply(attempt["id"])
    assert rows(service)[0]["state"] == "failed"
    with runtime.database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM public_notes").fetchone()[0] == 0
        assert (
            connection.execute("SELECT count(*) FROM autonomous_content_owners").fetchone()[0] == 0
        )


@pytest.mark.parametrize("activity_case", ["publish"], indirect=True)
def test_lost_success_receipt_is_atomic_and_recovery_only_reapplies_original_action(sealed):
    _, runtime, _, _, attempt, save = sealed
    identity = str(uuid4())
    save(actions=[action(identity), action(identity, "publish", version=1)])
    AutonomousChoices(runtime.database, runtime.clock).apply(attempt["id"])
    service = AutonomousContent(runtime.database, runtime.clock)
    with runtime.database.connect(write=True) as connection:
        connection.execute(
            "CREATE TRIGGER fail_publication_receipt BEFORE INSERT ON autonomous_content_actions "
            "WHEN NEW.state='published' BEGIN SELECT RAISE(ABORT,'synthetic disk failure'); END"
        )
    service.apply(attempt["id"])
    assert [r["state"] for r in rows(service)] == ["draft", "needs_reconciliation"]
    notes = PublicNotes(runtime.database)
    assert notes.show(identity)["published_revision"] is None
    with runtime.database.connect(write=True) as connection:
        assert pending_outputs(connection)
        connection.execute("DROP TRIGGER fail_publication_receipt")
    service.apply(attempt["id"])
    assert notes.show(identity)["version"] == 2
    assert [r["state"] for r in rows(service)] == ["draft", "published"]
    with runtime.database.snapshot() as connection:
        assert not pending_outputs(connection)


@pytest.mark.parametrize("activity_case", ["publish"], indirect=True)
def test_lost_commit_response_links_confirmed_success_without_second_publication(
    sealed, monkeypatch
):
    _, runtime, _, _, attempt, save = sealed
    identity = str(uuid4())
    save(actions=[action(identity), action(identity, "publish", version=1)])
    AutonomousChoices(runtime.database, runtime.clock).apply(attempt["id"])
    service = AutonomousContent(runtime.database, runtime.clock)
    original = service._apply_one

    def lost_response(attempt_id, command):
        original(attempt_id, command)
        raise sqlite3.OperationalError("synthetic lost commit response")

    monkeypatch.setattr(service, "_apply_one", lost_response)
    service.apply(attempt["id"])
    assert [r["state"] for r in rows(service)] == ["draft", "published"]
    assert PublicNotes(runtime.database).show(identity)["version"] == 2
    with runtime.database.snapshot() as connection:
        assert not pending_outputs(connection)


@pytest.mark.parametrize("sealed", ["existing"], indirect=True)
def test_next_round_only_receives_actual_versions_for_its_own_activity(sealed):
    _, runtime, _, source, _, _ = sealed
    identity = str(uuid4())
    service, _ = apply(sealed, [action(identity)])
    with runtime.database.snapshot() as connection:
        activity = connection.execute(
            "SELECT activity_id FROM autonomous_opportunities WHERE id=?", (source,)
        ).fetchone()[0]
        context = content_context(connection, activity)
        assert context == [
            {
                "kind": "note",
                "content_id": identity,
                "version": 1,
                "latest_revision": 1,
                "published_revision": None,
                "file_ids": [],
            }
        ]
        assert content_context(connection, str(uuid4())) == []
        assert content_context(connection, None) == []
