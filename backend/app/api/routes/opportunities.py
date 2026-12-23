"""User-sourced opportunity tracking; this module never fabricates listings."""

from __future__ import annotations

from datetime import date
from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.dependencies import AuditDep, AuthDep, DatabaseDep, EventsDep
from app.core.errors import ConflictError, NotFoundError
from app.core.utils import new_id, utc_now_iso
from app.models.entities import AuditEntry
from app.services.opportunity_discovery import discover_hackathons

router = APIRouter(prefix="/opportunities", tags=["opportunities"])

_OPPORTUNITY_SELECT = """
    SELECT o.*,
        (SELECT r.id FROM reminders r WHERE r.opportunity_id=o.id ORDER BY r.created_at DESC,r.id DESC LIMIT 1) AS reminder_id,
        (SELECT r.due_at FROM reminders r WHERE r.opportunity_id=o.id ORDER BY r.created_at DESC,r.id DESC LIMIT 1) AS reminder_due_at,
        (SELECT r.status FROM reminders r WHERE r.opportunity_id=o.id ORDER BY r.created_at DESC,r.id DESC LIMIT 1) AS reminder_status
    FROM opportunities o
"""


def _source_url(value: str) -> str:
    value = value.strip()
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Source URL is invalid") from exc
    if parsed.scheme.lower() not in {"http", "https"} or not hostname or parsed.username or parsed.password:
        raise ValueError("Source must be an http(s) URL without embedded credentials")
    netloc = hostname.lower()
    if ":" in netloc:
        netloc = f"[{netloc}]"
    if port is not None:
        netloc = f"{netloc}:{port}"
    return urlunsplit((parsed.scheme.lower(), netloc, parsed.path.rstrip("/"), parsed.query, ""))


class OpportunityCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(pattern="^(INTERNSHIP|COMPETITION|LEARNING|PROGRAM|PROJECT)$")
    title: str = Field(min_length=1, max_length=200)
    organization: str = Field(default="", max_length=160)
    source_url: str = Field(min_length=8, max_length=2048)
    source_label: str = Field(default="", max_length=160)
    summary: str = Field(default="", max_length=4000)
    deadline: date | None = None
    eligibility: str = Field(default="", max_length=4000)
    relevance_score: int = Field(default=50, ge=0, le=100)
    notes: str = Field(default="", max_length=4000)

    @field_validator("source_url")
    @classmethod
    def validate_source_url(cls, value: str) -> str:
        return _source_url(value)


class OpportunityUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str | None = Field(default=None, pattern="^(SAVED|ELIGIBLE|INELIGIBLE|APPLIED|IN_PROGRESS|CLOSED)$")
    eligibility: str | None = Field(default=None, max_length=4000)
    relevance_score: int | None = Field(default=None, ge=0, le=100)
    notes: str | None = Field(default=None, max_length=4000)
    deadline: date | None = None
    project_id: str | None = None
    preparation_plan_id: str | None = None


def _get(db: DatabaseDep, opportunity_id: str) -> dict:
    row = db.fetch_one(f"{_OPPORTUNITY_SELECT} WHERE o.id=?", (opportunity_id,))
    if row is None:
        raise NotFoundError("Opportunity not found", code="OPPORTUNITY_NOT_FOUND")
    return dict(row)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_opportunity(payload: OpportunityCreate, auth: AuthDep, db: DatabaseDep, events: EventsDep, audit: AuditDep) -> dict:
    source_url = _source_url(payload.source_url)
    if db.fetch_one("SELECT id FROM opportunities WHERE source_url=?", (source_url,)):
        raise ConflictError("This source URL is already saved", code="OPPORTUNITY_DUPLICATE")
    opportunity_id, now = new_id("opp"), utc_now_iso()
    db.execute(
        "INSERT INTO opportunities(id,kind,title,organization,source_url,source_label,summary,deadline,eligibility,relevance_score,notes,created_by,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (opportunity_id, payload.kind, payload.title.strip(), payload.organization.strip(), source_url, payload.source_label.strip(), payload.summary, payload.deadline.isoformat() if payload.deadline else None, payload.eligibility, payload.relevance_score, payload.notes, auth.user.id, now, now),
    )
    audit.record(AuditEntry(actor=auth.user.id, action="opportunity.create", entity_type="opportunity", entity_id=opportunity_id))
    events.emit(channel="system", event_type="opportunity.created", payload={"opportunity_id": opportunity_id, "kind": payload.kind})
    return _get(db, opportunity_id)


@router.get("/discover", summary="Refresh the attributed public Hack Club hackathon feed")
def discover_opportunities(
    auth: AuthDep,
    db: DatabaseDep,
    query: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
) -> dict:
    """Fetch one fixed, public source on demand; do not invent missing fields."""
    result = discover_hackathons(query=query, limit=limit, offset=offset)
    urls = [_source_url(item["url"]) for item in result["items"]]
    saved_by_url: dict[str, str] = {}
    if urls:
        placeholders = ",".join("?" for _ in urls)
        rows = db.fetch_all(
            f"SELECT id,source_url FROM opportunities WHERE source_url IN ({placeholders})",
            tuple(urls),
        )
        saved_by_url = {str(row["source_url"]): str(row["id"]) for row in rows}
    for item in result["items"]:
        item["saved_opportunity_id"] = saved_by_url.get(_source_url(item["url"]))
    return result


@router.get("")
def list_opportunities(auth: AuthDep, db: DatabaseDep, status_filter: str | None = Query(default=None, alias="status", pattern="^(SAVED|ELIGIBLE|INELIGIBLE|APPLIED|IN_PROGRESS|CLOSED)$"), limit: int = Query(default=100, ge=1, le=200)) -> dict:
    if status_filter:
        rows = db.fetch_all(f"{_OPPORTUNITY_SELECT} WHERE o.status=? ORDER BY CASE WHEN o.deadline IS NULL THEN 1 ELSE 0 END,o.deadline ASC,o.relevance_score DESC,o.updated_at DESC LIMIT ?", (status_filter, limit))
        total = db.fetch_one("SELECT COUNT(*) AS n FROM opportunities WHERE status=?", (status_filter,))
    else:
        rows = db.fetch_all(f"{_OPPORTUNITY_SELECT} ORDER BY CASE WHEN o.deadline IS NULL THEN 1 ELSE 0 END,o.deadline ASC,o.relevance_score DESC,o.updated_at DESC LIMIT ?", (limit,))
        total = db.fetch_one("SELECT COUNT(*) AS n FROM opportunities")
    return {"items": [dict(row) for row in rows], "total": int(total["n"]) if total else 0}


@router.patch("/{opportunity_id}")
def update_opportunity(opportunity_id: str, payload: OpportunityUpdate, auth: AuthDep, db: DatabaseDep, events: EventsDep, audit: AuditDep) -> dict:
    current = _get(db, opportunity_id)
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        return current
    project_id = changes.get("project_id", current["project_id"])
    plan_id = changes.get("preparation_plan_id", current["preparation_plan_id"])
    if "project_id" in changes and not changes["project_id"]:
        changes["project_id"] = None
        changes["preparation_plan_id"] = None
        project_id = None
        plan_id = None
    if project_id and db.fetch_one("SELECT id FROM projects WHERE id=?", (project_id,)) is None:
        raise NotFoundError("Project not found", code="PROJECT_NOT_FOUND")
    if plan_id and not project_id:
        raise ConflictError("Choose a project before linking its preparation plan", code="OPPORTUNITY_PROJECT_REQUIRED")
    if plan_id and db.fetch_one("SELECT id FROM project_plans WHERE id=? AND project_id=?", (plan_id, project_id)) is None:
        raise ConflictError("Preparation plan must belong to the selected project", code="OPPORTUNITY_PLAN_SCOPE_MISMATCH")
    for field in ("deadline",):
        if changes.get(field) is not None:
            changes[field] = changes[field].isoformat()
    assignments = [f"{field}=?" for field in changes]
    values = list(changes.values()) + [utc_now_iso(), opportunity_id]
    db.execute(f"UPDATE opportunities SET {','.join(assignments)},updated_at=? WHERE id=?", tuple(values))
    audit.record(AuditEntry(actor=auth.user.id, action="opportunity.update", entity_type="opportunity", entity_id=opportunity_id, detail={"fields": sorted(changes)}))
    events.emit(channel="system", event_type="opportunity.updated", payload={"opportunity_id": opportunity_id, "fields": sorted(changes)})
    return _get(db, opportunity_id)
