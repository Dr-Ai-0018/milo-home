"""Real session/API integration for activity reads, independent grants and controls."""

import time
from uuid import uuid4

from conftest import PASSWORD, activate
from test_autonomous_contract import operations

from milo_home.autonomous_inputs import (
    AutonomousActivityInput,
    AutonomousFirstOpportunity,
    AutonomousPolicyInput,
)
from milo_home.autonomous_models import AutonomousOverview
from milo_home.autonomous_sources import AutonomousSources


def setup_access(client):
    user = activate(client)[0].json()
    policy = client.app.state.autonomous_policy
    policy.set_access(user["id"], True)
    return user, policy, AutonomousSources(client.app.state.database)


def intention():
    return AutonomousActivityInput(
        title="<b>合成的事</b>", summary="保留纯文本", description="具体打算"
    )


def test_activity_access_is_independent_of_desk_enablement_and_publication(client, tmp_path):
    user, policy, _ = setup_access(client)
    assert client.get("/api/workspaces").json() == []
    assert client.get("/api/auth/me").json()["activity_access"]["state"] == "granted"
    response = client.get("/api/activities/overview")
    assert response.status_code == 200
    initial = AutonomousOverview.model_validate(response.json())
    assert initial.policy is None and initial.current_attempt is None
    assert initial.readiness.reason == "disabled" and initial.service.state == "disabled"
    disabled = policy.configure(AutonomousPolicyInput(purpose="暂未启用"), 0)
    assert not disabled["enabled"] and disabled["publication"]["mode"] == "draft_only"
    assert client.get("/api/activities").json() == {"activities": [], "next_before": None}
    client.app.state.work_access.register_workspace(str(uuid4()), "合成工作区", tmp_path)
    client.app.state.work_access.grant(user["id"])
    policy.set_access(user["id"], False)
    assert client.get("/api/workspaces").json()  # desk survives withdrawal of activity access
    assert client.get("/api/auth/me").json()["activity_access"]["state"] == "denied"
    for method, path, payload in operations():
        response = client.request(
            method, path, json=payload, headers={"Idempotency-Key": str(uuid4())}
        )
        assert response.status_code == 403
    client.post("/api/auth/logout")
    assert client.get("/api/activities").status_code == 401
    # Login and me project the same real grant, without changing the existing session semantics.
    response = client.post("/api/auth/login", json={"handle": "visitor", "password": PASSWORD})
    assert response.json()["activity_access"]["state"] == "denied"


def test_real_pages_preserve_sequence_and_frozen_source_after_edit(client, tmp_path):
    _, policy, sources = setup_access(client)
    workspace = str(uuid4())
    client.app.state.work_access.register_workspace(workspace, "合成工作区", tmp_path)
    first = AutonomousFirstOpportunity(id=uuid4(), due_at=int(time.time()) + 100)
    policy.configure(
        AutonomousPolicyInput(purpose="自由安排", enabled=True, workspace_id=workspace),
        0,
        first=first,
    )
    identities = [str(uuid4()) for _ in range(4)]
    for identity in identities[:3]:
        sources.create(identity, intention())
    page = client.get("/api/activities?limit=2").json()
    assert [item["id"] for item in page["activities"]] == identities[1:3][::-1]
    sources.create(identities[3], intention())
    second = client.get(f"/api/activities?limit=2&before={page['next_before']}").json()
    assert [item["id"] for item in second["activities"]] == identities[:1]
    identity = identities[0]
    source = sources.schedule(
        str(uuid4()), int(time.time()) + 200, 1, activity_id=identity, activity_revision=1
    )
    detail = client.get(f"/api/activities/{identity}").json()
    assert detail["title"] == "<b>合成的事</b>" and detail["description"] == "具体打算"
    assert detail["next_opportunity"] == source and detail["latest_attempt"] is None
    assert client.get(f"/api/activities/{identity}/attempts").json() == {
        "attempts": [],
        "next_before": None,
    }
    sources.revise(identity, intention().model_copy(update={"state": "set_aside"}), 1)
    assert client.get(f"/api/activities/{identity}").json()["next_opportunity"] is None
    overview = client.get("/api/activities/overview").json()
    assert overview["next_opportunity"]["id"] == str(first.id)
    assert overview["readiness"] == {"state": "waiting", "reason": "not_due"}
    for query in ("before=0", "before=9223372036854775808", "limit=51"):
        assert client.get("/api/activities?" + query).status_code == 422
    assert client.get(f"/api/activities/{uuid4()}").status_code == 404


def test_pause_resume_has_durable_idempotent_receipts_and_never_enables_or_claims(client):
    user, policy, _ = setup_access(client)
    policy.configure(AutonomousPolicyInput(purpose="仍未启用"), 0)
    key = str(uuid4())
    body = {"action": "pause", "expected_revision": 1}
    response = client.post("/api/activities/control", json=body, headers={"Idempotency-Key": key})
    assert response.status_code == 200
    paused = response.json()
    assert paused["starts_paused"] and paused["policy_revision"] == 2
    assert (
        client.post("/api/activities/control", json=body, headers={"Idempotency-Key": key}).json()
        == paused
    )
    resume = {"action": "resume", "expected_revision": 2}
    assert (
        client.post(
            "/api/activities/control", json=resume, headers={"Idempotency-Key": key}
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/activities/control", json=body, headers={"Idempotency-Key": str(uuid4())}
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/activities/control", json=resume, headers={"Idempotency-Key": str(uuid4())}
        ).status_code
        == 200
    )
    assert (
        client.post("/api/activities/control", json=body, headers={"Idempotency-Key": key}).json()
        == paused
    )
    overview = client.get("/api/activities/overview").json()
    assert not overview["policy"]["enabled"] and not overview["policy"]["starts_paused"]
    with client.app.state.database.connect() as connection:
        assert connection.execute("SELECT count(*) FROM autonomous_controls").fetchone()[0] == 2
        assert connection.execute("SELECT count(*) FROM autonomous_attempts").fetchone()[0] == 0
    policy.set_access(user["id"], False)
    assert (
        client.post(
            "/api/activities/control", json=body, headers={"Idempotency-Key": key}
        ).status_code
        == 403
    )


def test_attempt_reads_require_real_sources_and_unconnected_delivery_is_honest(client, tmp_path):
    _, policy, _ = setup_access(client)
    workspace = str(uuid4())
    client.app.state.work_access.register_workspace(workspace, "合成工作区", tmp_path)
    now = int(time.time())
    policy.clock = lambda: now
    first = AutonomousFirstOpportunity(id=uuid4(), due_at=now)
    policy.configure(
        AutonomousPolicyInput(purpose="合成来源", enabled=True, workspace_id=workspace),
        0,
        first=first,
    )
    overview = client.get("/api/activities/overview").json()
    assert overview["readiness"] == {"state": "blocked", "reason": "service_unavailable"}
    identity = str(uuid4())
    # Synthetic persisted execution fact only: there is no U1b launch method or model call.
    with client.app.state.database.connect(write=True) as connection:
        connection.execute(
            "UPDATE autonomous_opportunities SET state='claimed' WHERE id=?", (str(first.id),)
        )
        connection.execute(
            "INSERT INTO autonomous_attempts "
            "(id,revision,opportunity_id,opportunity_revision,state,created_at) "
            "VALUES (?,1,?,1,'reserved',?)",
            (identity, str(first.id), now),
        )
    response = client.get(f"/api/activity-attempts/{identity}")
    assert response.status_code == 200 and response.json()["activity_id"] is None
    assert client.get("/api/activities/overview").json()["current_attempt"]["id"] == identity
    for method, suffix, body in (
        ("GET", "receipt", None),
        ("GET", "files", None),
        ("GET", "publications", None),
        ("GET", f"files/{uuid4()}/download", None),
        ("POST", "files/archive", {"file_ids": None}),
        ("POST", "stop", {"expected_revision": 1}),
    ):
        response = client.request(
            method,
            f"/api/activity-attempts/{identity}/{suffix}",
            json=body,
            headers={"Idempotency-Key": str(uuid4())},
        )
        assert (
            response.status_code == 503
            and response.json()["error"]["code"] == "autonomous_unavailable"
        )
    assert client.get(f"/api/activity-attempts/{uuid4()}/files").status_code == 404
