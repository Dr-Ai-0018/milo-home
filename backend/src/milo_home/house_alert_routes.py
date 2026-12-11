"""A bearer principal can only submit bounded observations to its fixed target."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from .errors import ApiError
from .house_alert_models import AlertConversationView, AlertEventPage, AlertIntakeView
from .house_alert_store import HouseAlertStore
from .house_observations import Observation
from .house_operations import HouseOperations
from .house_operations_models import OperationPage
from .routes import User

router = APIRouter(prefix="/api")


@router.get("/conversations/{conversation_id}/operations", response_model=OperationPage)
def operations(
    conversation_id: UUID,
    request: Request,
    user: User,
    before: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    return HouseOperations(request.app.state.database).history(
        user["id"], str(conversation_id), before=before, limit=limit
    )


@router.post("/house-alerts/intake", response_model=AlertIntakeView, status_code=201)
def receive(
    body: Observation,
    request: Request,
    response: Response,
    idempotency_key: Annotated[UUID, Header()],
    authorization: Annotated[str | None, Header()] = None,
):
    if authorization is None or not authorization.startswith("Bearer "):
        raise ApiError(401, "house_alerts_unauthorized", "值守凭据无效。")
    receipt, created = HouseAlertStore(request.app.state.database).receive(
        authorization.removeprefix("Bearer "),
        idempotency_key,
        body,
    )
    response.status_code = 201 if created else 200
    return receipt


@router.get("/house-alerts/conversation", response_model=AlertConversationView)
def target(request: Request, user: User):
    return HouseAlertStore(request.app.state.database).conversation(user["id"])


@router.get("/conversations/{conversation_id}/alerts", response_model=AlertEventPage)
def events(
    conversation_id: UUID,
    request: Request,
    user: User,
    before: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    return HouseAlertStore(request.app.state.database).list_events(
        user["id"],
        str(conversation_id),
        before=before,
        limit=limit,
    )
