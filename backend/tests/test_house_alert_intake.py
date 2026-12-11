"""Real HTTP intake, machine isolation, durable transitions and owner visibility."""

from uuid import uuid4

import pytest
from conftest import activate, own_thread

from milo_home.database import Database
from milo_home.errors import ApiError
from milo_home.house_alert_models import AlertPolicy
from milo_home.house_alert_store import HouseAlertStore

SECRET = "synthetic-machine-key-for-alert-tests-only"


@pytest.fixture
def alerts(client):
    response, _ = activate(client)
    owner = response.json()["id"]
    now = [10000]
    store = HouseAlertStore(client.app.state.database, clock=lambda: now[0])
    policy = AlertPolicy(
        owner_id=owner,
        conversation_id=uuid4(),
        enabled=True,
        targets=[{"source_id": "host-cpu", "target_id": "host"}],
    )
    store.configure(policy, SECRET, 0)
    return store, policy, now


def observation(now, state="attention", **values):
    return {
        "version": 1,
        "source_version": 1,
        "source_id": "host-cpu",
        "target_id": "host",
        "condition": "cpu-sustained",
        "state": state,
        "observed_at": now,
        "expires_at": now + 120,
        "summary": "合成资源观察",
        "metrics": {"busy_percent": 85},
        **values,
    }


def receive(alerts, state="attention", **values):
    store, _, now = alerts
    return store.receive(SECRET, uuid4(), observation(now[0], state, **values))[0]


def test_machine_http_intake_is_idempotent_and_target_is_server_bound(client, alerts):
    _, policy, _ = alerts
    import time

    body = observation(int(time.time()))
    key = str(uuid4())
    headers = {"Authorization": "Bearer " + SECRET, "Idempotency-Key": key}
    first = client.post("/api/house-alerts/intake", json=body, headers=headers)
    assert first.status_code == 201
    replay = client.post("/api/house-alerts/intake", json=body, headers=headers)
    assert replay.status_code == 200 and replay.json() == first.json()
    changed = client.post(
        "/api/house-alerts/intake", json={**body, "summary": "变化"}, headers=headers
    )
    assert changed.status_code == 409
    forbidden = client.post(
        "/api/house-alerts/intake",
        json={**body, "conversation_id": str(uuid4())},
        headers={**headers, "Idempotency-Key": str(uuid4())},
    )
    assert forbidden.status_code == 422
    page = client.get(f"/api/conversations/{policy.conversation_id}/alerts").json()
    assert len(page["events"]) == 1
    assert page["events"][0]["sender"] == "值守"
    with client.app.state.database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM messages").fetchone()[0] == 0


def test_machine_credential_cannot_become_owner_or_use_old_apis(client, alerts):
    thread = own_thread(client)
    conversation = str(alerts[1].conversation_id)
    client.cookies.clear()
    headers = {"Authorization": "Bearer " + SECRET, "Idempotency-Key": str(uuid4())}
    for path, body in [
        (f"/api/threads/{thread}/messages", {"body": "尝试越权"}),
        (f"/api/conversations/{conversation}/messages", {"body": "尝试越权"}),
        (f"/api/threads/{thread}/conversations", {"title": "越权目标"}),
        (f"/api/conversations/{conversation}/knocks", {}),
    ]:
        assert client.post(path, json=body, headers=headers).status_code == 401
    assert client.get("/api/auth/me", headers=headers).status_code == 401
    assert (
        client.get(f"/api/conversations/{conversation}/alerts", headers=headers).status_code == 401
    )


def test_other_owner_cannot_read_events_or_discover_target(client, alerts):
    receive(alerts)
    target = str(alerts[1].conversation_id)
    assert client.get("/api/house-alerts/conversation").json()["conversation_id"] == target
    activate(client, "other")
    assert client.get(f"/api/conversations/{target}/alerts").status_code == 404
    assert client.get("/api/house-alerts/conversation").json() == {"conversation_id": None}


def test_normal_baseline_steady_anomaly_upgrade_and_recovery(alerts):
    _, policy, now = alerts
    assert receive(alerts, "normal")["event_id"] is None
    now[0] += 60
    incident = receive(alerts)
    assert incident["outcome"] == "recorded"
    now[0] += 60
    assert receive(alerts)["outcome"] == "unchanged"
    now[0] += 60
    assert receive(alerts, "critical")["outcome"] == "recorded"
    now[0] += 60
    assert receive(alerts, "normal")["outcome"] == "recorded"
    events = alerts[0].list_events(str(policy.owner_id), str(policy.conversation_id))["events"]
    assert [event["state"] for event in events] == ["normal", "critical", "attention"]
    assert len({event["incident_id"] for event in events}) == 1


def test_repeated_incident_cools_down_but_never_hides_critical(alerts):
    _, _, now = alerts
    receive(alerts)
    now[0] += 60
    receive(alerts, "normal")
    now[0] += 60
    assert receive(alerts)["outcome"] == "cooldown"
    now[0] += 1800
    assert receive(alerts)["outcome"] == "recorded"
    now[0] += 60
    assert receive(alerts, "critical")["outcome"] == "recorded"


def test_stale_out_of_order_conflict_and_future_never_recover(alerts):
    store, policy, now = alerts
    receive(alerts)
    now[0] += 60
    assert receive(alerts, "normal", observed_at=now[0] - 61)["outcome"] == "stale"
    assert receive(alerts, "normal", expires_at=now[0])["outcome"] == "stale"
    with pytest.raises(ApiError, match="house_alerts_clock_invalid"):
        receive(alerts, "normal", observed_at=now[0] + 1)
    now[0] -= 60
    with pytest.raises(ApiError, match="house_alerts_observation_conflict"):
        receive(alerts, "normal")
    assert len(store.list_events(str(policy.owner_id), str(policy.conversation_id))["events"]) == 1


def test_bad_credential_target_and_disabled_identity_are_closed(alerts):
    store, policy, now = alerts
    with pytest.raises(ApiError, match="house_alerts_unauthorized"):
        store.receive("wrong", uuid4(), observation(now[0]))
    with pytest.raises(ApiError, match="house_alerts_target_rejected"):
        receive(alerts, target_id="somewhere-else")
    store.configure(policy.model_copy(update={"enabled": False}), SECRET, 1)
    with pytest.raises(ApiError, match="house_alerts_disabled"):
        receive(alerts)


def test_ordinary_native_wakeup_still_requires_registered_shared_money_gate(alerts):
    store, policy, _ = alerts
    with pytest.raises(ValueError, match="registered shared dollar gate"):
        store.configure(policy.model_copy(update={"wake_enabled": True}), SECRET, 1)
    assert store.conversation(str(policy.owner_id))["conversation_id"] == str(
        policy.conversation_id
    )
    with store.database.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM house_alert_revisions").fetchone()[0] == 1


def test_conversation_directory_marks_only_server_bound_alert_target(client, alerts):
    _, policy, _ = alerts
    thread = own_thread(client)
    rows = client.get(f"/api/threads/{thread}/conversations").json()
    marked = [row for row in rows if row["house_alerts"]]
    assert [row["id"] for row in marked] == [str(policy.conversation_id)]
    assert marked[0]["message_count"] == 0


def test_copy_retains_events_but_requires_explicit_identity_rebind(alerts, tmp_path):
    store, policy, now = alerts
    event = receive(alerts)
    destination = tmp_path / "copy.sqlite3"
    store.database.backup(destination)
    copied = HouseAlertStore(Database(destination), clock=lambda: now[0])
    with pytest.raises(ApiError, match="house_alerts_binding_changed"):
        copied.receive(SECRET, uuid4(), observation(now[0]))
    copied.configure(policy, SECRET, 1)
    page = copied.list_events(str(policy.owner_id), str(policy.conversation_id))
    assert page["events"][0]["id"] == event["event_id"]


def test_pagination_keeps_exclusive_order_and_does_not_consume_events(alerts):
    store, policy, now = alerts
    for state in ("attention", "critical", "normal"):
        receive(alerts, state)
        now[0] += 60
    page = store.list_events(str(policy.owner_id), str(policy.conversation_id), limit=2)
    assert page["has_more"]
    older = store.list_events(
        str(policy.owner_id),
        str(policy.conversation_id),
        before=page["next_before"],
        limit=2,
    )
    assert len(older["events"]) == 1
    assert older["events"][0]["sequence"] < page["events"][-1]["sequence"]
