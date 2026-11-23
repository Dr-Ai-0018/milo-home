"""U1a declarations. Authenticated requests fail honestly until persistence is connected."""

from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Header, Query, Response

from .autonomous_delivery_models import (
    AutonomousArchiveInput,
    AutonomousFilePage,
    AutonomousPublicationPage,
    AutonomousReceiptView,
)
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
from .errors import ApiError
from .routes import User

NOTICE = "Contract-only (U1a). Returns 503 until the corresponding backend stage is connected."
router = APIRouter(prefix="/api", tags=["autonomous-activities"])
Before = Annotated[int | None, Query(ge=1, le=2**63 - 1)]
Limit = Annotated[int, Query(ge=1, le=50)]
Key = Annotated[UUID, Header(alias="Idempotency-Key")]


def unavailable() -> NoReturn:
    raise ApiError(503, "autonomous_unavailable", "自主活动尚未接通，请稍后再看。")


@router.get("/activities/overview", response_model=AutonomousOverview, description=NOTICE)
def overview(user: User):
    unavailable()


@router.get("/activities", response_model=AutonomousActivityPage, description=NOTICE)
def activities(user: User, before: Before = None, limit: Limit = 20):
    unavailable()


@router.post("/activities/control", response_model=AutonomousControlReceipt, description=NOTICE)
def control(body: AutonomousControlInput, user: User, idempotency_key: Key):
    unavailable()


@router.get(
    "/activities/{activity_id}", response_model=AutonomousActivityDetail, description=NOTICE
)
def activity(activity_id: UUID, user: User):
    unavailable()


@router.get(
    "/activities/{activity_id}/attempts", response_model=AutonomousAttemptPage, description=NOTICE
)
def attempts(activity_id: UUID, user: User, before: Before = None, limit: Limit = 20):
    unavailable()


@router.get(
    "/activity-attempts/{attempt_id}", response_model=AutonomousAttemptView, description=NOTICE
)
def attempt(attempt_id: UUID, user: User):
    unavailable()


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
def stop(attempt_id: UUID, body: AutonomousStopInput, user: User, idempotency_key: Key):
    unavailable()


@router.get(
    "/activity-attempts/{attempt_id}/receipt",
    response_model=AutonomousReceiptView,
    description=NOTICE,
)
def receipt(attempt_id: UUID, user: User):
    unavailable()


@router.get(
    "/activity-attempts/{attempt_id}/files", response_model=AutonomousFilePage, description=NOTICE
)
def files(attempt_id: UUID, user: User):
    unavailable()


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
def download(attempt_id: UUID, file_id: UUID, user: User):
    unavailable()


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
def archive(attempt_id: UUID, body: AutonomousArchiveInput, user: User):
    unavailable()


@router.get(
    "/activity-attempts/{attempt_id}/publications",
    response_model=AutonomousPublicationPage,
    description=NOTICE,
)
def publications(attempt_id: UUID, user: User):
    unavailable()
