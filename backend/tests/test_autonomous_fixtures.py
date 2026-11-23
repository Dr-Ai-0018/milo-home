"""Shared scenes describe coherent API packets rather than invented page states."""

import base64
import hashlib
import json
from pathlib import Path
from typing import get_type_hints

import pytest
from fastapi.routing import APIRoute
from pydantic import TypeAdapter

from milo_home.app import create_app
from milo_home.autonomous_delivery_models import AutonomousArchiveInput
from milo_home.autonomous_routes import router as autonomous_router
from milo_home.config import Settings
from milo_home.routes import router as session_router
from milo_home.schemas import ErrorEnvelope
from milo_home.work_routes import router as work_router

ROOT = Path(__file__).resolve().parents[2]
DOCUMENT = json.loads((ROOT / "examples/autonomous-activities.json").read_text())
PATHS = DOCUMENT["paths"]
NOW = DOCUMENT["observed_at"]


@pytest.fixture(scope="module")
def routes():
    app = create_app(
        Settings(database=Path("/schema-only/home.sqlite3"), origins=("https://home.test",))
    )
    declarations = [
        route
        for router in (session_router, work_router, autonomous_router)
        for route in router.routes
        if isinstance(route, APIRoute)
    ]
    return declarations, app.openapi()


def body(case, name):
    return next(packet["body"] for packet in case["responses"] if packet["path"] == PATHS[name])


def scene(name):
    return next(case for case in DOCUMENT["scenarios"] if case["name"] == name)


@pytest.mark.parametrize("case", DOCUMENT["scenarios"], ids=lambda case: case["name"])
def test_every_shared_packet_matches_declared_route_models_and_statuses(case, routes):
    assert DOCUMENT["synthetic"] is True
    assert DOCUMENT["implementation_stage"] == "contract_only"
    declarations, schema = routes
    for packet in case["responses"]:
        route = next(
            route
            for route in declarations
            if packet["method"] in route.methods and route.path_regex.fullmatch(packet["path"])
        )
        status = packet["status"]
        operation = schema["paths"][route.path][packet["method"].lower()]
        assert str(status) in operation["responses"]
        model = ErrorEnvelope if status >= 400 else route.response_model
        validated = TypeAdapter(model).validate_python(packet["body"])
        assert (
            TypeAdapter(model).dump_python(validated, mode="json", exclude_unset=True)
            == packet["body"]
        )
        if "request_body" in packet:
            request_type = get_type_hints(route.endpoint)["body"]
            request = TypeAdapter(request_type).validate_python(packet["request_body"])
            assert request.expected_revision >= 1
            assert packet["headers"]["Idempotency-Key"]


def test_permission_and_configuration_are_independent():
    granted = scene("granted_without_desk")
    assert body(granted, "me")["activity_access"]["state"] == "granted"
    assert body(granted, "workspaces") == []
    assert body(granted, "overview")["policy"] is None
    denied = scene("desk_without_activity_access")
    assert body(denied, "workspaces")
    assert body(denied, "me")["activity_access"]["state"] == "denied"
    assert next(p for p in denied["responses"] if p["path"] == PATHS["overview"])["status"] == 403
    disabled = scene("granted_but_disabled")
    assert body(disabled, "me")["activity_access"]["state"] == "granted"
    assert body(disabled, "overview")["policy"]["enabled"] is False
    assert "activity_access" not in body(scene("legacy_backend_missing_access_field"), "me")
    assert body(scene("backend_not_connected"), "me")["activity_access"] is None


def test_saved_sources_attempts_and_results_do_not_pretend_background_work():
    empty = body(scene("enabled_without_opportunity"), "overview")
    assert empty["policy"]["enabled"] and empty["next_opportunity"] is None
    free = body(scene("first_free_choice"), "overview")["next_opportunity"]
    assert free["source"] == "free_choice" and free["activity_id"] is None
    resting = scene("rest_without_next_check")
    assert body(resting, "attempt")["state"] == "completed"
    assert body(resting, "receipt")["goal_completed"] is False
    assert body(resting, "receipt")["next_check_at"] is None
    assert body(resting, "overview")["current_attempt"] is None
    deferred = scene("deferred_with_saved_time")
    due = body(deferred, "overview")["next_opportunity"]["due_at"]
    assert body(deferred, "receipt")["next_check_at"] == due > NOW
    for case in DOCUMENT["scenarios"]:
        packets = {p["path"]: p for p in case["responses"] if p["status"] == 200}
        if PATHS["attempt"] not in packets:
            continue
        attempt = packets[PATHS["attempt"]]["body"]
        assert body(case, "activity")["latest_attempt"] == attempt
        assert body(case, "attempts")["attempts"] == [attempt]
        for name in ("receipt", "files", "publications"):
            if PATHS[name] in packets:
                assert packets[PATHS[name]]["body"]["attempt_id"] == attempt["id"]


def test_future_pause_stop_and_independent_expiry_have_distinct_evidence():
    paused = scene("pause_future_keeps_current_running")
    assert body(paused, "overview")["policy"]["starts_paused"] is True
    assert body(paused, "overview")["current_attempt"]["state"] == "running"
    stopping = scene("stop_requested_is_not_confirmed")
    assert body(stopping, "stop")["state"] == "requested"
    assert body(stopping, "stop")["confirmed_at"] is None
    assert body(scene("stop_confirmed"), "attempt")["ended_at"] is not None
    service = body(scene("independent_service_expiry"), "overview")
    assert service["service"]["expires_at"] < service["expires_at"]
    assert service["service"]["expires_at"] < service["current_attempt"]["expires_at"]
    expired = body(scene("all_execution_evidence_expired"), "overview")
    assert expired["expires_at"] < NOW
    assert expired["current_attempt"]["expires_at"] < NOW
    packets = scene("access_revoked_then_old_response_arrives")["responses"]
    assert packets[0]["body"]["activity_access"]["state"] == "denied"
    assert packets[1]["status"] == 403
    assert packets[2]["delivery_phase"] == "late_response_from_previous_access"


def test_file_bytes_and_publication_snapshots_are_explicit():
    private = scene("private_files_and_draft")
    files = body(private, "files")["files"]
    assert len(files) == len(DOCUMENT["binary_fixtures"]) == 2
    for declared, fixture in zip(files, DOCUMENT["binary_fixtures"], strict=True):
        content = base64.b64decode(fixture["body_base64"], validate=True)
        assert declared["size_bytes"] == len(content)
        assert declared["sha256"] == hashlib.sha256(content).hexdigest()
        assert declared["id"] == fixture["id"]
    publication = body(private, "publications")["publications"][0]
    assert publication["state"] == "draft"
    assert set(publication["file_ids"]) < {file["id"] for file in files}
    public = scene("authorized_publication")
    assert body(public, "overview")["policy"]["publication"]["sources"] == ["activity_output"]
    withdrawn = scene("withdrawn_content_keeps_private_files")
    assert body(withdrawn, "publications")["publications"][0]["state"] == "withdrawn"
    assert body(withdrawn, "files") == body(private, "files")
    assert AutonomousArchiveInput(file_ids=None).file_ids is None
