"""Authenticated one-shot personal reminders."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.dependencies import AuthDep, ReminderServiceDep
from app.services.reminders import Reminder, ReminderService

router = APIRouter(prefix="/reminders", tags=["reminders"])


class ReminderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=1000)
    due_at: datetime
    project_id: str | None = Field(default=None, max_length=80)
    task_id: str | None = Field(default=None, max_length=80)
    opportunity_id: str | None = Field(default=None, max_length=80)

    @field_validator("due_at")
    @classmethod
    def validate_due_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("due_at must include an explicit timezone offset")
        current = datetime.now(timezone.utc)
        normalized = value.astimezone(timezone.utc)
        if normalized <= current:
            raise ValueError("due_at must be in the future")
        if normalized > current + timedelta(days=365 * 2):
            raise ValueError("due_at cannot be more than two years away")
        return value


class ReminderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str | None
    task_id: str | None
    opportunity_id: str | None
    created_by: str
    title: str
    body: str
    due_at: str
    status: str
    created_at: str
    updated_at: str
    delivered_at: str | None
    cancelled_at: str | None
    delivery_event_seq: int | None


class ReminderPage(BaseModel):
    items: list[ReminderRead]
    total: int
    limit: int
    offset: int


def _read(reminder: Reminder) -> ReminderRead:
    return ReminderRead.model_validate(reminder)


@router.post("", response_model=ReminderRead, status_code=status.HTTP_201_CREATED, summary="Schedule a reminder")
def create_reminder(payload: ReminderCreate, auth: AuthDep, service: ReminderServiceDep) -> ReminderRead:
    return _read(service.create(
        title=payload.title,
        body=payload.body,
        due_at=payload.due_at,
        created_by=auth.user.id,
        project_id=payload.project_id,
        task_id=payload.task_id,
        opportunity_id=payload.opportunity_id,
    ))


@router.get("", response_model=ReminderPage, summary="List reminders")
def list_reminders(
    auth: AuthDep,
    service: ReminderServiceDep,
    reminder_status: Annotated[Literal["SCHEDULED", "DELIVERED", "CANCELLED"] | None, Query(alias="status")] = None,
    project_id: Annotated[str | None, Query(max_length=80)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ReminderPage:
    items, total = service.list(status=reminder_status, project_id=project_id, limit=limit, offset=offset)
    return ReminderPage(items=[_read(item) for item in items], total=total, limit=limit, offset=offset)


@router.get("/{reminder_id}", response_model=ReminderRead, summary="Get a reminder")
def get_reminder(reminder_id: str, auth: AuthDep, service: ReminderServiceDep) -> ReminderRead:
    return _read(service.get(reminder_id))


@router.post("/{reminder_id}/cancel", response_model=ReminderRead, summary="Cancel a scheduled reminder")
def cancel_reminder(reminder_id: str, auth: AuthDep, service: ReminderServiceDep) -> ReminderRead:
    return _read(service.cancel(reminder_id, actor=auth.user.id))
