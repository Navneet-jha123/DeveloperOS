"""Task request and response schemas."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.enums import TaskEventType, TaskPriority, TaskStatus


class TaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=8000)
    priority: TaskPriority = TaskPriority.MEDIUM
    due_at: datetime | None = None
    module_key: str | None = Field(default=None, max_length=80)
    assigned_agent: str | None = Field(default=None, max_length=120)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("title")
    @classmethod
    def _validate_title(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("title must not be blank")
        return cleaned

    @field_validator("description")
    @classmethod
    def _validate_description(cls, value: str) -> str:
        return value.strip()

    @field_validator("due_at")
    @classmethod
    def _validate_due_at(cls, value: datetime | None) -> datetime | None:
        return _utc_deadline(value)


class TaskUpdate(BaseModel):
    """Only non-lifecycle fields may be patched here.

    Status changes go through the dedicated transition endpoint so that the
    state machine and the event log cannot be bypassed.
    """

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=8000)
    priority: TaskPriority | None = None
    due_at: datetime | None = None
    module_key: str | None = Field(default=None, max_length=80)
    assigned_agent: str | None = Field(default=None, max_length=120)
    metadata: dict[str, Any] | None = None

    @field_validator("title")
    @classmethod
    def _validate_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("title must not be blank")
        return cleaned

    @field_validator("description")
    @classmethod
    def _validate_description(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None

    @field_validator("due_at")
    @classmethod
    def _validate_due_at(cls, value: datetime | None) -> datetime | None:
        return _utc_deadline(value)


class TaskTransition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: TaskStatus
    message: str = Field(default="", max_length=2000)
    error_code: str | None = Field(default=None, max_length=80)
    error_message: str | None = Field(default=None, max_length=4000)
    actor: str = Field(default="user", max_length=80)

    @field_validator("actor")
    @classmethod
    def _validate_actor(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("actor must not be blank")
        return cleaned


class TaskCancel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(default="", max_length=2000)
    actor: str = Field(default="user", max_length=80)


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    module_key: str | None
    title: str
    description: str
    priority: TaskPriority
    due_at: datetime | None
    status: TaskStatus
    assigned_agent: str | None
    attempts: int
    error_code: str | None
    error_message: str | None
    result: dict[str, Any]
    metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    cancelled_at: datetime | None
    allowed_transitions: list[TaskStatus] = Field(default_factory=list)


def _utc_deadline(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("due_at must include a timezone offset")
    return value.astimezone(UTC)


class TaskEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    task_id: str
    event_type: TaskEventType
    from_status: TaskStatus | None
    to_status: TaskStatus | None
    actor: str
    message: str
    payload: dict[str, Any]
    created_at: datetime
