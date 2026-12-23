"""Credential-free creator references, content plans and publish approvals."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.api.dependencies import ApprovalServiceDep, AuditDep, AuthDep, DatabaseDep, EventsDep, ReminderServiceDep
from app.core.errors import ConflictError, NotFoundError
from app.core.utils import new_id, utc_now_iso
from app.models.entities import AuditEntry
from app.services.reminders import ReminderService

router = APIRouter(prefix="/creator", tags=["creator"])


def _profile_url(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise ValueError("Profile URL is invalid") from exc
    if parts.scheme.lower() != "https" or not host or parts.username or parts.password:
        raise ValueError("Profile URL must use HTTPS and cannot contain credentials")
    netloc = host.lower() + (f":{port}" if port else "")
    return urlunsplit(("https", netloc, parts.path.rstrip("/"), parts.query, ""))


def _scheduled(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Scheduled time must include a timezone")
    return value.astimezone(UTC).isoformat(timespec="seconds")


def _validate_schedule(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Scheduled time must include a timezone")
    normalized = value.astimezone(UTC)
    now = datetime.now(UTC)
    if normalized <= now:
        raise ValueError("Scheduled time must be in the future")
    if normalized > now + timedelta(days=365 * 2):
        raise ValueError("Scheduled time cannot be more than two years away")
    return value


def _create_review_reminder(
    reminders: ReminderService,
    conn,
    *,
    title: str,
    scheduled_at: str,
    created_by: str,
) -> tuple[str, str, str | None, dict[str, object]]:
    return reminders.create_in_transaction(
        conn,
        title=f"Review content: {title}"[:200],
        body="Review this creator content and publish it manually. No automatic publishing will occur.",
        due_at=datetime.fromisoformat(scheduled_at),
        created_by=created_by,
        reminder_id=None,
    )


class AccountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    platform: str = Field(pattern="^(YOUTUBE|INSTAGRAM|TIKTOK|LINKEDIN|GITHUB|OTHER)$")
    display_name: str = Field(min_length=1, max_length=160)
    handle: str = Field(default="", max_length=120)
    profile_url: str = Field(default="", max_length=2048)
    notes: str = Field(default="", max_length=2000)

    @field_validator("profile_url")
    @classmethod
    def validate_profile_url(cls, value: str) -> str:
        return _profile_url(value)


class ContentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: str
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=12000)
    scheduled_at: datetime | None = None

    @field_validator("scheduled_at")
    @classmethod
    def validate_schedule_timezone(cls, value: datetime | None) -> datetime | None:
        return _validate_schedule(value)


class ContentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = Field(default=None, min_length=1, max_length=12000)
    scheduled_at: datetime | None = None

    @field_validator("scheduled_at")
    @classmethod
    def validate_schedule_timezone(cls, value: datetime | None) -> datetime | None:
        return _validate_schedule(value)


class CreatorMetricCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: str = Field(min_length=1, max_length=80)
    content_id: str | None = Field(default=None, min_length=1, max_length=80)
    observed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    followers: int | None = Field(default=None, ge=0, le=1_000_000_000_000_000)
    impressions: int | None = Field(default=None, ge=0, le=1_000_000_000_000_000)
    views: int | None = Field(default=None, ge=0, le=1_000_000_000_000_000)
    likes: int | None = Field(default=None, ge=0, le=1_000_000_000_000_000)
    comments: int | None = Field(default=None, ge=0, le=1_000_000_000_000_000)
    shares: int | None = Field(default=None, ge=0, le=1_000_000_000_000_000)
    clicks: int | None = Field(default=None, ge=0, le=1_000_000_000_000_000)
    notes: str = Field(default="", max_length=2000)

    @field_validator("observed_at")
    @classmethod
    def validate_observation_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Observation time must include a timezone")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def require_a_metric(self) -> CreatorMetricCreate:
        if not any(getattr(self, name) is not None for name in (
            "followers", "impressions", "views", "likes", "comments", "shares", "clicks"
        )):
            raise ValueError("At least one performance metric must be supplied")
        return self


def _content(db: DatabaseDep, content_id: str) -> dict:
    row = db.fetch_one(
        "SELECT c.*,a.platform,a.display_name AS account_name,a.handle,a.profile_url, "
        "ap.status AS approval_status FROM creator_content c "
        "JOIN creator_accounts a ON a.id=c.account_id "
        "LEFT JOIN approvals ap ON ap.id=c.approval_id WHERE c.id=?",
        (content_id,),
    )
    if row is None:
        raise NotFoundError("Content plan not found", code="CREATOR_CONTENT_NOT_FOUND")
    return dict(row)


@router.post("/accounts", status_code=status.HTTP_201_CREATED)
def create_account(payload: AccountCreate, auth: AuthDep, db: DatabaseDep, events: EventsDep, audit: AuditDep) -> dict:
    account_id, now = new_id("acct"), utc_now_iso()
    db.execute(
        "INSERT INTO creator_accounts(id,platform,display_name,handle,profile_url,notes,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (account_id, payload.platform, payload.display_name.strip(), payload.handle.strip(), payload.profile_url, payload.notes, auth.user.id, now, now),
    )
    audit.record(AuditEntry(actor=auth.user.id, action="creator.account.add", entity_type="creator_account", entity_id=account_id))
    events.emit(channel="system", event_type="creator.account_added", payload={"account_id": account_id, "platform": payload.platform})
    return dict(db.fetch_one("SELECT * FROM creator_accounts WHERE id=?", (account_id,)))


@router.get("/accounts")
def list_accounts(auth: AuthDep, db: DatabaseDep) -> list[dict]:
    return [dict(row) for row in db.fetch_all("SELECT id,platform,display_name,handle,profile_url,notes,created_at,updated_at FROM creator_accounts ORDER BY updated_at DESC")]


@router.post("/metrics", status_code=status.HTTP_201_CREATED)
def create_metric_snapshot(
    payload: CreatorMetricCreate,
    auth: AuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
) -> dict:
    account = db.fetch_one("SELECT id FROM creator_accounts WHERE id=?", (payload.account_id,))
    if account is None:
        raise NotFoundError("Creator account reference not found", code="CREATOR_ACCOUNT_NOT_FOUND")
    if payload.content_id:
        content = db.fetch_one(
            "SELECT account_id FROM creator_content WHERE id=?", (payload.content_id,)
        )
        if content is None:
            raise NotFoundError("Content plan not found", code="CREATOR_CONTENT_NOT_FOUND")
        if content["account_id"] != payload.account_id:
            raise ConflictError(
                "Content metrics must use the content's creator account",
                code="CREATOR_METRIC_ACCOUNT_MISMATCH",
            )

    metric_id, now = new_id("metric"), utc_now_iso()
    observed_at = payload.observed_at.isoformat(timespec="seconds")
    values = payload.model_dump()
    db.execute(
        "INSERT INTO creator_metric_snapshots(" 
        "id,account_id,content_id,observed_at,followers,impressions,views,likes,comments,shares,clicks,notes,created_by,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            metric_id, payload.account_id, payload.content_id, observed_at,
            values["followers"], values["impressions"], values["views"],
            values["likes"], values["comments"], values["shares"], values["clicks"],
            payload.notes.strip(), auth.user.id, now,
        ),
    )
    audit.record(AuditEntry(
        actor=auth.user.id,
        action="creator.metric.record",
        entity_type="creator_metric_snapshot",
        entity_id=metric_id,
        detail={"account_id": payload.account_id, "content_id": payload.content_id},
    ))
    events.emit(
        channel="system",
        event_type="creator.metric_recorded",
        payload={"metric_id": metric_id, "account_id": payload.account_id, "content_id": payload.content_id},
    )
    row = db.fetch_one(
        "SELECT m.*,a.platform,a.display_name AS account_name,a.handle,c.title AS content_title "
        "FROM creator_metric_snapshots m JOIN creator_accounts a ON a.id=m.account_id "
        "LEFT JOIN creator_content c ON c.id=m.content_id WHERE m.id=?",
        (metric_id,),
    )
    return dict(row)


@router.get("/metrics")
def list_metric_snapshots(
    auth: AuthDep,
    db: DatabaseDep,
    account_id: str | None = Query(default=None, min_length=1, max_length=80),
    content_id: str | None = Query(default=None, min_length=1, max_length=80),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    clauses: list[str] = []
    params: list[object] = []
    if account_id is not None:
        clauses.append("m.account_id=?")
        params.append(account_id)
    if content_id is not None:
        clauses.append("m.content_id=?")
        params.append(content_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    count = db.fetch_one(
        f"SELECT COUNT(*) AS total FROM creator_metric_snapshots m {where}", tuple(params)
    )
    rows = db.fetch_all(
        "SELECT m.id,m.account_id,m.content_id,m.observed_at,m.followers,m.impressions,m.views,"
        "m.likes,m.comments,m.shares,m.clicks,m.notes,m.created_at,a.platform,"
        "a.display_name AS account_name,a.handle,c.title AS content_title "
        "FROM creator_metric_snapshots m JOIN creator_accounts a ON a.id=m.account_id "
        "LEFT JOIN creator_content c ON c.id=m.content_id "
        f"{where} ORDER BY m.observed_at DESC,m.created_at DESC,m.id DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    )
    total = int(count["total"]) if count else 0
    return {
        "items": [dict(row) for row in rows],
        "limit": limit,
        "offset": offset,
        "total": total,
        "truncated": offset + len(rows) < total,
    }


@router.post("/content", status_code=status.HTTP_201_CREATED)
def create_content(payload: ContentCreate, auth: AuthDep, db: DatabaseDep, events: EventsDep, reminders: ReminderServiceDep) -> dict:
    content_id, now = new_id("content"), utc_now_iso()
    schedule = _scheduled(payload.scheduled_at)
    reminder_metadata = None
    with db.transaction() as conn:
        if conn.execute("SELECT id FROM creator_accounts WHERE id=?", (payload.account_id,)).fetchone() is None:
            raise NotFoundError("Creator account reference not found", code="CREATOR_ACCOUNT_NOT_FOUND")
        conn.execute(
            "INSERT INTO creator_content(id,account_id,title,body,scheduled_at,status,created_by,created_at,updated_at) VALUES(?,?,?,?,?,? ,?,?,?)",
            (content_id, payload.account_id, payload.title.strip(), payload.body, schedule, "SCHEDULED" if schedule else "DRAFT", auth.user.id, now, now),
        )
        if schedule:
            reminder_metadata = _create_review_reminder(
                reminders, conn, title=payload.title.strip(),
                scheduled_at=schedule, created_by=auth.user.id,
            )
            conn.execute("UPDATE creator_content SET scheduled_reminder_id=? WHERE id=?", (reminder_metadata[0], content_id))
    if reminder_metadata:
        reminders.publish_created(
            reminder_id=reminder_metadata[0], due_at=reminder_metadata[1], created_by=auth.user.id,
            project_id=reminder_metadata[2], task_id=None, event=reminder_metadata[3],
        )
    events.emit(channel="system", event_type="creator.content_created", payload={"content_id": content_id, "account_id": payload.account_id})
    return _content(db, content_id)


@router.get("/content")
def list_content(auth: AuthDep, db: DatabaseDep, limit: int = Query(default=100, ge=1, le=200)) -> dict:
    rows = db.fetch_all(
        "SELECT c.*,a.platform,a.display_name AS account_name,a.handle,a.profile_url,ap.status AS approval_status "
        "FROM creator_content c JOIN creator_accounts a ON a.id=c.account_id "
        "LEFT JOIN approvals ap ON ap.id=c.approval_id ORDER BY COALESCE(c.scheduled_at,c.created_at),c.created_at DESC LIMIT ?",
        (limit,),
    )
    count = db.fetch_one("SELECT COUNT(*) AS n FROM creator_content")
    return {"items": [dict(row) for row in rows], "total": int(count["n"]) if count else 0}


@router.patch("/content/{content_id}")
def update_content(content_id: str, payload: ContentUpdate, auth: AuthDep, db: DatabaseDep, events: EventsDep, reminders: ReminderServiceDep) -> dict:
    current = _content(db, content_id)
    if current["status"] == "AWAITING_APPROVAL" and current["approval_status"] == "PENDING":
        raise ConflictError("Cancel the pending approval before editing this draft", code="CREATOR_APPROVAL_PENDING")
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        return current
    if "scheduled_at" in changes:
        changes["scheduled_at"] = _scheduled(changes["scheduled_at"])
    schedule = changes.get("scheduled_at", current["scheduled_at"])
    reminder_id = current.get("scheduled_reminder_id")
    created_reminder = None
    cancelled_reminder = None
    with db.transaction() as conn:
        fresh = conn.execute(
            "SELECT c.status,c.approval_id,ap.status AS approval_status,c.scheduled_at,c.scheduled_reminder_id,c.title "
            "FROM creator_content c LEFT JOIN approvals ap ON ap.id=c.approval_id WHERE c.id=?",
            (content_id,),
        ).fetchone()
        if fresh is None:
            raise NotFoundError("Content plan not found", code="CREATOR_CONTENT_NOT_FOUND")
        if fresh["status"] == "AWAITING_APPROVAL" and fresh["approval_status"] == "PENDING":
            raise ConflictError("Cancel the pending approval before editing this draft", code="CREATOR_APPROVAL_PENDING")

        old_reminder_id = fresh["scheduled_reminder_id"]
        old_reminder = conn.execute("SELECT status,due_at FROM reminders WHERE id=?", (old_reminder_id,)).fetchone() if old_reminder_id else None
        title = str(changes.get("title", fresh["title"])).strip()
        schedule_changed = "scheduled_at" in changes and schedule != fresh["scheduled_at"]
        title_changed = "title" in changes and title != fresh["title"]
        schedule_is_future = bool(schedule and datetime.fromisoformat(str(schedule)) > datetime.now(UTC))
        rebuild_reminder = schedule_changed or bool(
            schedule_is_future and (old_reminder is None or (title_changed and old_reminder["status"] == "SCHEDULED"))
        )
        if title_changed and old_reminder and old_reminder["status"] == "SCHEDULED":
            # If a due reminder is waiting for the worker, preserve it rather
            # than trying to move an already-due review time into the future.
            rebuild_reminder = rebuild_reminder and schedule_is_future

        if rebuild_reminder and old_reminder_id and old_reminder and old_reminder["status"] == "SCHEDULED":
            due_at, event = reminders.cancel_in_transaction(conn, reminder_id=str(old_reminder_id))
            if event:
                cancelled_reminder = (str(old_reminder_id), due_at, event)
        assignments = [f"{key}=?" for key in changes]
        values = list(changes.values())
        if rebuild_reminder:
            assignments.append("scheduled_reminder_id=?")
            reminder_id = None
            if schedule:
                created_reminder = _create_review_reminder(
                    reminders, conn, title=title,
                    scheduled_at=str(schedule), created_by=auth.user.id,
                )
                reminder_id = created_reminder[0]
            values.append(reminder_id)
        if "scheduled_at" in changes and fresh["status"] != "AWAITING_APPROVAL":
            assignments.append("status=?")
            values.append("SCHEDULED" if schedule else "DRAFT")
        if fresh["status"] == "AWAITING_APPROVAL":
            assignments.extend(["approval_id=NULL", "status=?"])
            values.append("SCHEDULED" if schedule else "DRAFT")
        values.extend([utc_now_iso(), content_id])
        conn.execute(f"UPDATE creator_content SET {','.join(assignments)},updated_at=? WHERE id=?", tuple(values))
    if cancelled_reminder:
        reminders.publish_cancelled(
            reminder_id=cancelled_reminder[0], actor=auth.user.id,
            due_at=cancelled_reminder[1], event=cancelled_reminder[2],
        )
    if created_reminder:
        reminders.publish_created(
            reminder_id=created_reminder[0], due_at=created_reminder[1], created_by=auth.user.id,
            project_id=created_reminder[2], task_id=None, event=created_reminder[3],
        )
    events.emit(channel="system", event_type="creator.content_updated", payload={"content_id": content_id})
    return _content(db, content_id)


@router.post("/content/{content_id}/request-publish-approval")
def request_publish_approval(content_id: str, auth: AuthDep, db: DatabaseDep, approvals: ApprovalServiceDep, events: EventsDep, audit: AuditDep) -> dict:
    content = _content(db, content_id)
    if content["status"] == "AWAITING_APPROVAL" and content["approval_status"] == "PENDING":
        raise ConflictError("This content already has a pending approval", code="CREATOR_APPROVAL_PENDING")
    parameters = {
        "content_id": content_id,
        "account_id": content["account_id"],
        "platform": content["platform"],
        "handle": content["handle"],
        "profile_url": content["profile_url"],
        "title": content["title"],
        "body": content["body"],
        "scheduled_at": content["scheduled_at"],
    }
    approval = approvals.create(
        operation="content.publish",
        parameters=parameters,
        reason="Review this exact content and destination before any external publication.",
        user_id=auth.user.id,
    )
    db.execute("UPDATE creator_content SET status='AWAITING_APPROVAL',approval_id=?,updated_at=? WHERE id=?", (approval.id, utc_now_iso(), content_id))
    audit.record(AuditEntry(actor=auth.user.id, action="creator.publish_review.request", entity_type="creator_content", entity_id=content_id, detail={"approval_id": approval.id}))
    events.emit(channel="system", event_type="creator.publish_review_requested", payload={"content_id": content_id, "approval_id": approval.id})
    return {"content": _content(db, content_id), "approval_id": approval.id, "external_publish_supported": False}
