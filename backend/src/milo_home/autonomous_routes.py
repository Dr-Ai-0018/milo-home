"""Private activity reads, future-start control and durable current-attempt stops."""

from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from .autonomous_delivery_models import (
    AutonomousArchiveInput,
    AutonomousFilePage,
    AutonomousPublicationPage,
    AutonomousReceiptView,
)
from .autonomous_file_routes import download_response
from .autonomous_files import read_files
from .autonomous_models import (
    AutonomousActivityDetail,
    AutonomousActivityPage,
    AutonomousAttemptPage,
    AutonomousAttemptView,
    AutonomousControlInput,
    AutonomousControlReceipt,
    AutonomousOverview,
    AutonomousStopInput,
    AutonomousStopReceipt,
)
from .autonomous_results import read_receipt
from .errors import ApiError
from .routes import User

NOTICE = (
    "Requires independent activity access. "
    "Persistence reads, future-start control, finite scheduling and native stop are connected. "
    "Receipt, file and publication delivery return 503 until connected; historical attempts "
    "without native execution evidence also return 503 for stop."
)
router = APIRouter(prefix="/api", tags=["autonomous-activities"])
Before = Annotated[int | None, Query(ge=1, le=2**63 - 1)]
Limit = Annotated[int, Query(ge=1, le=50)]
Key = Annotated[UUID, Header(alias="Idempotency-Key")]


def unavailable() -> NoReturn:
    raise ApiError(503, "autonomous_unavailable", "这项活动能力尚未接通，请稍后再看。")


@router.get("/activities/overview", response_model=AutonomousOverview, description=NOTICE)
def overview(request: Request, user: User):
    return request.app.state.autonomous_queries.overview(user["id"])


@router.get("/activities", response_model=AutonomousActivityPage, description=NOTICE)
def activities(request: Request, user: User, before: Before = None, limit: Limit = 20):
    return request.app.state.autonomous_queries.activities(user["id"], before, limit)


@router.post("/activities/control", response_model=AutonomousControlReceipt, description=NOTICE)
def control(body: AutonomousControlInput, request: Request, user: User, idempotency_key: Key):
    return request.app.state.autonomous_policy.control(user["id"], body, str(idempotency_key))


@router.get(
    "/activities/{activity_id}", response_model=AutonomousActivityDetail, description=NOTICE
)
def activity(activity_id: UUID, request: Request, user: User):
    return request.app.state.autonomous_queries.activity(user["id"], str(activity_id))


@router.get(
    "/activities/{activity_id}/attempts", response_model=AutonomousAttemptPage, description=NOTICE
)
def attempts(
    activity_id: UUID, request: Request, user: User, before: Before = None, limit: Limit = 20
):
    return request.app.state.autonomous_queries.attempts(
        user["id"], str(activity_id), before, limit
    )


@router.get(
    "/activity-attempts/{attempt_id}", response_model=AutonomousAttemptView, description=NOTICE
)
def attempt(attempt_id: UUID, request: Request, user: User):
    return request.app.state.autonomous_queries.attempt(user["id"], str(attempt_id))


@router.post(
    "/activity-attempts/{attempt_id}/stop",
    response_model=AutonomousStopReceipt,
    status_code=202,
    responses={
        200: {
            "model": AutonomousStopReceipt,
            "description": "Stop already confirmed",
        },
    },
    description=NOTICE,
)
def stop(
    attempt_id: UUID,
    body: AutonomousStopInput,
    request: Request,
    response: Response,
    user: User,
    idempotency_key: Key,
):
    receipt = request.app.state.autonomous_execution.request_stop(
        user["id"], str(attempt_id), body.expected_revision, str(idempotency_key)
    )
    response.status_code = 200 if receipt["state"] == "confirmed" else 202
    return receipt


@router.get(
    "/activity-attempts/{attempt_id}/receipt",
    response_model=AutonomousReceiptView,
    description=NOTICE,
)
def receipt(attempt_id: UUID, request: Request, user: User):
    return read_receipt(request.app.state.database, user["id"], str(attempt_id))


@router.get(
    "/activity-attempts/{attempt_id}/files", response_model=AutonomousFilePage, description=NOTICE
)
def files(attempt_id: UUID, request: Request, user: User):
    return read_files(request.app.state.database, user["id"], str(attempt_id))


@router.get(
    "/activity-attempts/{attempt_id}/files/{file_id}/download",
    response_class=Response,
    responses={
        200: {
            "content": {
                "application/octet-stream": {
                    "schema": {
                        "type": "string",
                        "format": "binary",
                    },
                },
            },
        },
    },
    description=NOTICE,
)
def download(attempt_id: UUID, file_id: UUID, request: Request, user: User):
    return download_response(request, user["id"], str(attempt_id), [str(file_id)], archive=False)


@router.post(
    "/activity-attempts/{attempt_id}/files/archive",
    response_class=Response,
    responses={
        200: {
            "content": {
                "application/zip": {
                    "schema": {
                        "type": "string",
                        "format": "binary",
                    },
                },
            },
        },
    },
    description=NOTICE,
)
def archive(attempt_id: UUID, body: AutonomousArchiveInput, request: Request, user: User):
    selected = list(map(str, body.file_ids)) if body.file_ids is not None else None
    return download_response(request, user["id"], str(attempt_id), selected, archive=True)


@router.get(
    "/activity-attempts/{attempt_id}/publications",
    response_model=AutonomousPublicationPage,
    description=NOTICE,
)
def publications(attempt_id: UUID, request: Request, user: User):
    request.app.state.autonomous_queries.attempt(user["id"], str(attempt_id))
    unavailable()
