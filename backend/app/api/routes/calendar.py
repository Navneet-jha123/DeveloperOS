"""Authenticated, local-first calendar events for personal planning."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.api.dependencies import AuditDep, AuthDep, DatabaseDep, EventsDep, require_auth
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.utils import new_id, utc_now_iso
from app.models.entities import AuditEntry

router = APIRouter(
    prefix="/calendar",
    tags=["calendar"],
    dependencies=[Depends(require_auth)],
)
MAX_RANGE = timedelta(days=366)


def _require_aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Calendar timestamps must include a timezone offset")
    return value


def _utc_text(value: datetime) -> str:
    return _require_aware(value).astimezone(UTC).isoformat(timespec="milliseconds")


def _range_text(start: datetime | None, end: datetime | None) -> tuple[str, str]:
    if (start is None) != (end is None):
        raise AppError("Both start and end are required for a calendar range.", status_code=422, code="CALENDAR_RANGE_INVALID")
    if start is None or end is None:
        start = datetime.now(UTC)
        end = start + timedelta(days=31)
    try:
        start = _require_aware(start)
        end = _require_aware(end)
    except ValueError as exc:
        raise AppError(str(exc), status_code=422, code="CALENDAR_RANGE_INVALID") from exc
    if _utc_text(end) <= _utc_text(start) or end - start > MAX_RANGE:
        raise AppError("Calendar range must be positive and no longer than 366 days.", status_code=422, code="CALENDAR_RANGE_INVALID")
    return _utc_text(start), _utc_text(end)


class CalendarEventCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    starts_at: datetime
    ends_at: datetime
    project_id: str | None = Field(default=None, max_length=80)
    timezone_name: str = Field(default="UTC", min_length=1, max_length=80)

    @field_validator("title")
    @classmethod
    def title_is_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Calendar event title cannot be blank")
        return value

    @field_validator("starts_at", "ends_at")
    @classmethod
    def timestamps_are_aware(cls, value: datetime) -> datetime:
        return _require_aware(value)

    @field_validator("timezone_name")
    @classmethod
    def timezone_is_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Timezone name cannot be blank")
        return value

    @model_validator(mode="after")
    def end_follows_start(self):
        if _utc_text(self.ends_at) <= _utc_text(self.starts_at):
            raise ValueError("Calendar event end must be after its start")
        return self


class CalendarEventUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    project_id: str | None = Field(default=None, max_length=80)
    timezone_name: str | None = Field(default=None, min_length=1, max_length=80)

    @model_validator(mode="after")
    def reject_null_for_non_nullable_fields(self):
        for name in ("title", "description", "starts_at", "ends_at", "timezone_name"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        if self.title is not None:
            self.title = self.title.strip()
            if not self.title:
                raise ValueError("Calendar event title cannot be blank")
        return self

    @field_validator("starts_at", "ends_at")
    @classmethod
    def optional_timestamps_are_aware(cls, value: datetime | None) -> datetime | None:
        return _require_aware(value) if value is not None else None

    @field_validator("timezone_name")
    @classmethod
    def optional_timezone_is_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if not value:
            raise ValueError("Timezone name cannot be blank")
        return value


def _project_for_event(db: DatabaseDep, project_id: str | None):
    if project_id is None:
        return None
    project = db.fetch_one("SELECT id,name,status FROM projects WHERE id=?", (project_id,))
    if project is None:
        raise NotFoundError("Project not found", code="PROJECT_NOT_FOUND")
    if project["status"] != "ACTIVE":
        raise ConflictError("Calendar events cannot be assigned to an archived project", code="PROJECT_ARCHIVED")
    return project


def _event_or_404(db: DatabaseDep, event_id: str):
    row = db.fetch_one(
        "SELECT event.*,project.name AS project_name FROM calendar_events event "
        "LEFT JOIN projects project ON project.id=event.project_id WHERE event.id=?",
        (event_id,),
    )
    if row is None:
        raise NotFoundError("Calendar event not found", code="CALENDAR_EVENT_NOT_FOUND")
    return row


@router.get("/events")
def list_calendar_events(
    auth: AuthDep,
    db: DatabaseDep,
    start: datetime | None = None,
    end: datetime | None = None,
    project_id: str | None = None,
    event_status: Literal["SCHEDULED", "COMPLETED", "CANCELLED"] | None = Query(default="SCHEDULED", alias="status"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    start_text, end_text = _range_text(start, end)
    clauses = ["event.starts_at<?", "event.ends_at>? "]
    params: list[Any] = [end_text, start_text]
    if event_status:
        clauses.append("event.status=?")
        params.append(event_status)
    if project_id:
        clauses.append("event.project_id=?")
        params.append(project_id)
    where = " AND ".join(clauses)
    count = db.fetch_one(
        f"SELECT COUNT(*) AS total FROM calendar_events event WHERE {where}", tuple(params)
    )
    rows = db.fetch_all(
        "SELECT event.*,project.name AS project_name FROM calendar_events event "
        "LEFT JOIN projects project ON project.id=event.project_id "
        f"WHERE {where} ORDER BY event.starts_at,event.id LIMIT ? OFFSET ?",
        (*params, limit, offset),
    )
    return {
        "items": [dict(row) for row in rows],
        "total": int(count["total"]) if count else 0,
        "limit": limit,
        "offset": offset,
        "range": {"start": start_text, "end": end_text},
    }


@router.post("/events", status_code=status.HTTP_201_CREATED)
def create_calendar_event(
    payload: CalendarEventCreate,
    auth: AuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
) -> dict[str, Any]:
    project = _project_for_event(db, payload.project_id)
    now, event_id = utc_now_iso(), new_id("cal")
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO calendar_events(id,project_id,title,description,starts_at,ends_at,timezone_name,status,created_by,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,'SCHEDULED',?,?,?)",
            (event_id, payload.project_id, payload.title.strip(), payload.description, _utc_text(payload.starts_at), _utc_text(payload.ends_at), payload.timezone_name, auth.user.id, now, now),
        )
    audit.record(AuditEntry(actor=auth.user.id, action="calendar.create", entity_type="calendar_event", entity_id=event_id, detail={"project_id": payload.project_id}))
    events.emit(channel="system", event_type="calendar.event_created", payload={"event_id": event_id, "project_id": payload.project_id})
    return dict(_event_or_404(db, event_id))


@router.patch("/events/{event_id}")
def update_calendar_event(
    event_id: str,
    payload: CalendarEventUpdate,
    auth: AuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
) -> dict[str, Any]:
    changes = payload.model_dump(exclude_unset=True)
    with db.transaction() as conn:
        current = conn.execute("SELECT * FROM calendar_events WHERE id=?", (event_id,)).fetchone()
        if current is None:
            raise NotFoundError("Calendar event not found", code="CALENDAR_EVENT_NOT_FOUND")
        if current["status"] != "SCHEDULED":
            raise ConflictError("Only scheduled calendar events can be edited", code="CALENDAR_EVENT_TERMINAL")
        if not changes:
            return dict(_event_or_404(db, event_id))
        values = {
            "title": current["title"],
            "description": current["description"],
            "starts_at": datetime.fromisoformat(current["starts_at"]),
            "ends_at": datetime.fromisoformat(current["ends_at"]),
            "project_id": current["project_id"],
            "timezone_name": current["timezone_name"],
        }
        values.update(changes)
        values["title"] = values["title"].strip()
        if not values["title"]:
            raise AppError("Calendar event title cannot be blank", status_code=422, code="CALENDAR_TITLE_EMPTY")
        starts_at = _require_aware(values["starts_at"])
        ends_at = _require_aware(values["ends_at"])
        if _utc_text(ends_at) <= _utc_text(starts_at):
            raise AppError("Calendar event end must be after its start", status_code=422, code="CALENDAR_RANGE_INVALID")
        _project_for_event(db, values["project_id"])
        now = utc_now_iso()
        conn.execute(
            "UPDATE calendar_events SET project_id=?,title=?,description=?,starts_at=?,ends_at=?,timezone_name=?,updated_at=? WHERE id=?",
            (values["project_id"], values["title"], values["description"], _utc_text(starts_at), _utc_text(ends_at), values["timezone_name"], now, event_id),
        )
    audit.record(AuditEntry(actor=auth.user.id, action="calendar.update", entity_type="calendar_event", entity_id=event_id, detail={"fields": sorted(changes)}))
    events.emit(channel="system", event_type="calendar.event_updated", payload={"event_id": event_id})
    return dict(_event_or_404(db, event_id))


def _transition_event(event_id: str, target: Literal["COMPLETED", "CANCELLED"], auth: AuthDep, db: DatabaseDep, audit: AuditDep, events: EventsDep):
    now = utc_now_iso()
    column = "completed_at" if target == "COMPLETED" else "cancelled_at"
    with db.transaction() as conn:
        current = conn.execute("SELECT status FROM calendar_events WHERE id=?", (event_id,)).fetchone()
        if current is None:
            raise NotFoundError("Calendar event not found", code="CALENDAR_EVENT_NOT_FOUND")
        if current["status"] == target:
            return dict(_event_or_404(db, event_id))
        if current["status"] != "SCHEDULED":
            raise ConflictError("Calendar event is already closed", code="CALENDAR_EVENT_TERMINAL")
        conn.execute(f"UPDATE calendar_events SET status=?,{column}=?,updated_at=? WHERE id=?", (target, now, now, event_id))
    audit.record(AuditEntry(actor=auth.user.id, action=f"calendar.{target.lower()}", entity_type="calendar_event", entity_id=event_id, detail={}))
    events.emit(channel="system", event_type=f"calendar.event_{target.lower()}", payload={"event_id": event_id})
    return dict(_event_or_404(db, event_id))


@router.post("/events/{event_id}/complete")
def complete_calendar_event(event_id: str, auth: AuthDep, db: DatabaseDep, audit: AuditDep, events: EventsDep):
    return _transition_event(event_id, "COMPLETED", auth, db, audit, events)


@router.post("/events/{event_id}/cancel")
def cancel_calendar_event(event_id: str, auth: AuthDep, db: DatabaseDep, audit: AuditDep, events: EventsDep):
    return _transition_event(event_id, "CANCELLED", auth, db, audit, events)
