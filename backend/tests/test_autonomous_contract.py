"""Frozen interface shapes must remain private and reproducible as stages connect."""

import json
from pathlib import Path
from uuid import UUID

import pytest
from conftest import activate
from pydantic import ValidationError

from milo_home.app import create_app
from milo_home.autonomous_delivery_models import AutonomousArchiveInput, AutonomousReceiptView
from milo_home.autonomous_models import (
    AutonomousOpportunityView,
    AutonomousPublicationPolicy,
    AutonomousStopReceipt,
)
from milo_home.config import Settings

ROOT = Path(__file__).resolve().parents[2]
IDENTITY = str(UUID(int=10))
ATTEMPT = f"/api/activity-attempts/{IDENTITY}"
ACTIVITY = f"/api/activities/{IDENTITY}"


def operations():
    return [
        ("GET", "/api/activities/overview", None),
        ("GET", "/api/activities", None),
        ("GET", ACTIVITY, None),
        ("GET", f"{ACTIVITY}/attempts", None),
        ("GET", ATTEMPT, None),
        ("GET", f"{ATTEMPT}/receipt", None),
        ("GET", f"{ATTEMPT}/files", None),
        ("GET", f"{ATTEMPT}/publications", None),
        ("GET", f"{ATTEMPT}/files/{IDENTITY}/download", None),
        ("POST", f"{ATTEMPT}/files/archive", {"file_ids": None}),
        ("POST", f"{ATTEMPT}/stop", {"expected_revision": 1}),
        ("POST", "/api/activities/control", {"action": "pause", "expected_revision": 1}),
    ]


def test_every_route_checks_independent_permission_and_does_not_write_when_denied(client):
    # All declared endpoints use the existing session, independently of desk access.
    for method, path, payload in operations():
        response = client.request(method, path, json=payload, headers={"Idempotency-Key": IDENTITY})
        assert response.status_code == 401
    activate(client)
    me = client.get("/api/auth/me").json()
    assert me["activity_access"]["state"] == "denied"
    assert client.get("/api/workspaces").json() == []
    with client.app.state.database.connect() as connection:
        before = connection.iterdump()
        original = list(before)
    for method, path, payload in operations():
        response = client.request(method, path, json=payload, headers={"Idempotency-Key": IDENTITY})
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "activity_access_denied"
        assert response.headers["cache-control"] == "no-store"
    with client.app.state.database.connect() as connection:
        assert list(connection.iterdump()) == original


def test_export_matches_actual_routes_without_opening_database(tmp_path):
    database = tmp_path / "not-created.sqlite3"
    schema = create_app(Settings(database=database, origins=("https://home.test",))).openapi()
    assert schema == json.loads((ROOT / "contracts/openapi.json").read_text())
    assert not database.exists()
    declarations = [
        operation
        for path, methods in schema["paths"].items()
        if path.startswith(("/api/activities", "/api/activity-attempts"))
        for operation in methods.values()
    ]
    assert len(declarations) == 12
    for operation in declarations:
        assert operation["security"] == [{"APIKeyCookie": []}]
        assert "independent activity access" in operation["description"]
        assert operation["responses"]["503"]["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/ErrorEnvelope"
        }


@pytest.mark.parametrize("file_ids", [[], [IDENTITY, IDENTITY]])
def test_empty_or_duplicate_archive_selection_is_not_all_files(file_ids):
    with pytest.raises(ValidationError):
        AutonomousArchiveInput.model_validate({"file_ids": file_ids})
    assert AutonomousArchiveInput(file_ids=None).file_ids is None


def test_free_choice_is_a_real_source_and_does_not_fabricate_an_activity():
    source = {
        "id": IDENTITY,
        "revision": 1,
        "policy_revision": 1,
        "source": "free_choice",
        "activity_id": None,
        "activity_revision": None,
        "state": "scheduled",
        "due_at": 100,
    }
    AutonomousOpportunityView.model_validate(source)
    for changes in [
        {"source": "activity"},
        {"activity_id": IDENTITY},
        {"activity_revision": 1},
    ]:
        with pytest.raises(ValidationError):
            AutonomousOpportunityView.model_validate({**source, **changes})


def test_stopping_does_not_claim_termination_and_receipt_cannot_invent_a_choice():
    stop = {
        "operation_id": IDENTITY,
        "attempt_id": IDENTITY,
        "state": "requested",
        "requested_at": 100,
        "confirmed_at": None,
    }
    AutonomousStopReceipt.model_validate(stop)
    with pytest.raises(ValidationError):
        AutonomousStopReceipt.model_validate({**stop, "state": "confirmed"})
    with pytest.raises(ValidationError):
        AutonomousReceiptView.model_validate(
            {
                "attempt_id": IDENTITY,
                "state": "pending",
                "text": "虚构已完成",
                "choice": "finish",
                "goal_completed": True,
                "next_check_at": None,
            }
        )


def test_publication_needs_explicit_scope_and_does_not_grant_private_sources():
    policy = {"mode": "draft_only", "kinds": [], "sources": []}
    AutonomousPublicationPolicy.model_validate(policy)
    for changes in [
        {"mode": "publish_authorized"},
        {"sources": ["private_message"], "kinds": ["note"]},
        {"kinds": ["work"]},
    ]:
        with pytest.raises(ValidationError):
            AutonomousPublicationPolicy.model_validate({**policy, **changes})
