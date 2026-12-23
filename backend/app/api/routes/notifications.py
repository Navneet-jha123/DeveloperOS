"""Authenticated persistent notification inbox."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict

from app.api.dependencies import AuthDep, NotificationServiceDep
from app.services.notifications import Notification, NotificationService

router = APIRouter(prefix="/notifications", tags=["notifications"])


class NotificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    event_seq: int
    category: str
    tone: str
    title: str
    body: str
    source_type: str
    source_id: str | None
    created_at: str
    read_at: str | None
    dismissed_at: str | None


class NotificationPage(BaseModel):
    items: list[NotificationRead]
    total: int
    unread_count: int
    limit: int
    offset: int


def _read(item: Notification) -> NotificationRead:
    return NotificationRead.model_validate(item)


@router.get("", response_model=NotificationPage, summary="List persistent notifications")
def list_notifications(
    auth: AuthDep,
    service: NotificationServiceDep,
    unread_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> NotificationPage:
    items, total, unread_count = service.list(unread_only=unread_only, limit=limit, offset=offset)
    return NotificationPage(items=[_read(item) for item in items], total=total, unread_count=unread_count, limit=limit, offset=offset)


@router.get("/unread-count", summary="Count unread notifications")
def get_unread_count(auth: AuthDep, service: NotificationServiceDep) -> dict[str, int]:
    return {"unread_count": service.unread_count()}


@router.post("/read-all", summary="Mark all visible notifications read")
def mark_all_read(auth: AuthDep, service: NotificationServiceDep) -> dict[str, int]:
    return {"updated_count": service.mark_all_read(actor=auth.user.id)}


@router.post("/{notification_id}/read", response_model=NotificationRead, summary="Mark one notification read")
def mark_read(notification_id: str, auth: AuthDep, service: NotificationServiceDep) -> NotificationRead:
    return _read(service.mark_read(notification_id, actor=auth.user.id))


@router.post("/{notification_id}/dismiss", response_model=NotificationRead, summary="Dismiss one notification")
def dismiss(notification_id: str, auth: AuthDep, service: NotificationServiceDep) -> NotificationRead:
    return _read(service.dismiss(notification_id, actor=auth.user.id))
