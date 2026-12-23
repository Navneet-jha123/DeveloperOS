"""Local project-idea capture, evidence review and explicit plan promotion.

No external discovery or AI-generated research is claimed. Ideas, evidence and
rubric ratings are supplied by the user; the aggregate score is arithmetic over
those ratings.
"""

from __future__ import annotations

import json
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.dependencies import AuditDep, AuthDep, DatabaseDep, EventsDep, require_auth
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.utils import new_id, utc_now_iso
from app.models.entities import AuditEntry

router = APIRouter(prefix="/ideas", tags=["project ideas"], dependencies=[Depends(require_auth)])

_SCORE_FIELDS = (
    "problem_clarity", "user_evidence", "technical_feasibility", "resource_fit", "differentiation",
)
_TERMINAL_STATUSES = {"REJECTED", "PROMOTED", "ARCHIVED"}
_LATEST_COLUMNS = (
    "latest_review_id", "latest_review_revision", "latest_review_idea_revision",
    *(f"latest_{field}" for field in _SCORE_FIELDS),
    "latest_rationale", "latest_reviewed_by", "latest_reviewed_at",
)

_SELECT = """
SELECT i.*,
       r.id AS latest_review_id,
       r.revision AS latest_review_revision,
       r.idea_revision AS latest_review_idea_revision,
       r.problem_clarity AS latest_problem_clarity,
       r.user_evidence AS latest_user_evidence,
       r.technical_feasibility AS latest_technical_feasibility,
       r.resource_fit AS latest_resource_fit,
       r.differentiation AS latest_differentiation,
       r.rationale AS latest_rationale,
       r.reviewed_by AS latest_reviewed_by,
       r.reviewed_at AS latest_reviewed_at
FROM project_ideas i
LEFT JOIN project_idea_reviews r
  ON r.idea_id=i.id
 AND r.revision=(SELECT MAX(rr.revision) FROM project_idea_reviews rr WHERE rr.idea_id=i.id)
"""


def _source_url(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    try:
        parsed = urlsplit(value.strip())
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Source URL is invalid") from exc
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not hostname or parsed.username or parsed.password:
        raise ValueError("Source must be an http(s) URL without embedded credentials")
    host = hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    netloc = f"{host}:{port}" if port is not None else host
    # Query strings and fragments may carry tracking or bearer secrets.
    return urlunsplit((scheme, netloc, parsed.path.rstrip("/"), "", ""))


class IdeaCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    problem_statement: str = Field(min_length=1, max_length=6000)
    target_users: str = Field(default="", max_length=2000)
    proposed_solution: str = Field(default="", max_length=6000)
    evidence_notes: str = Field(default="", max_length=8000)
    source_url: str | None = Field(default=None, max_length=2048)
    project_id: str | None = Field(default=None, min_length=1, max_length=80)

    @field_validator("title", "problem_statement")
    @classmethod
    def require_nonblank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be blank")
        return value

    @field_validator("source_url")
    @classmethod
    def normalize_source_url(cls, value: str | None) -> str | None:
        return _source_url(value)


class IdeaUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=200)
    problem_statement: str | None = Field(default=None, min_length=1, max_length=6000)
    target_users: str | None = Field(default=None, max_length=2000)
    proposed_solution: str | None = Field(default=None, max_length=6000)
    evidence_notes: str | None = Field(default=None, max_length=8000)
    source_url: str | None = Field(default=None, max_length=2048)
    project_id: str | None = Field(default=None, min_length=1, max_length=80)

    @field_validator("title", "problem_statement")
    @classmethod
    def require_nonblank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be blank")
        return value

    @field_validator("source_url")
    @classmethod
    def normalize_source_url(cls, value: str | None) -> str | None:
        return _source_url(value)


class IdeaReviewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    problem_clarity: int = Field(ge=0, le=5)
    user_evidence: int = Field(ge=0, le=5)
    technical_feasibility: int = Field(ge=0, le=5)
    resource_fit: int = Field(ge=0, le=5)
    differentiation: int = Field(ge=0, le=5)
    rationale: str = Field(min_length=1, max_length=6000)

    @field_validator("rationale")
    @classmethod
    def require_nonblank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Review rationale cannot be blank")
        return value


class IdeaDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["SELECTED", "REJECTED", "ARCHIVED"]
    note: str = Field(default="", max_length=2000)


class IdeaPromotion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=80)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    objective: str | None = Field(default=None, min_length=1, max_length=8000)
    requirements: list[str] = Field(default_factory=list, max_length=100)
    architecture: str = Field(default="", max_length=12000)
    milestones: list[str] = Field(default_factory=list, max_length=100)


def _read_idea(row) -> dict:
    result = dict(row)
    review_id = result.get("latest_review_id")
    review = None
    if review_id is not None:
        review = {
            "id": review_id,
            "revision": int(result["latest_review_revision"]),
            "idea_revision": int(result["latest_review_idea_revision"]),
            **{field: int(result[f"latest_{field}"]) for field in _SCORE_FIELDS},
            "rationale": result["latest_rationale"],
            "reviewed_by": result["latest_reviewed_by"],
            "reviewed_at": result["latest_reviewed_at"],
        }
        total = sum(review[field] for field in _SCORE_FIELDS)
        review["score_percent"] = total * 4
        review["score_out_of_five"] = round(total / 5, 1)
        review["is_current"] = review["idea_revision"] == int(result["content_revision"])
    for column in _LATEST_COLUMNS:
        result.pop(column, None)
    result["latest_review"] = review
    return result


def _get_idea(db: DatabaseDep, idea_id: str) -> dict:
    row = db.fetch_one(f"{_SELECT} WHERE i.id=?", (idea_id,))
    if row is None:
        raise NotFoundError("Project idea not found", code="IDEA_NOT_FOUND")
    return _read_idea(row)


def _require_project(db: DatabaseDep, project_id: str, *, active: bool = False):
    row = db.fetch_one("SELECT id,status FROM projects WHERE id=?", (project_id,))
    if row is None:
        raise NotFoundError("Project not found", code="PROJECT_NOT_FOUND")
    if active and row["status"] != "ACTIVE":
        raise ConflictError("Project is archived", code="PROJECT_ARCHIVED")
    return row


def _review_history(db: DatabaseDep, idea: dict) -> list[dict]:
    rows = db.fetch_all(
        "SELECT id,revision,idea_revision,problem_clarity,user_evidence,technical_feasibility,resource_fit,differentiation,rationale,reviewed_by,reviewed_at "
        "FROM project_idea_reviews WHERE idea_id=? ORDER BY revision DESC",
        (idea["id"],),
    )
    history = []
    for row in rows:
        item = dict(row)
        total = sum(int(item[field]) for field in _SCORE_FIELDS)
        item["score_percent"] = total * 4
        item["score_out_of_five"] = round(total / 5, 1)
        item["is_current"] = int(item["idea_revision"]) == int(idea["content_revision"])
        history.append(item)
    return history


@router.post("", status_code=status.HTTP_201_CREATED)
def create_idea(payload: IdeaCreate, auth: AuthDep, db: DatabaseDep, audit: AuditDep, events: EventsDep) -> dict:
    if payload.project_id:
        _require_project(db, payload.project_id, active=True)
    idea_id, now = new_id("idea"), utc_now_iso()
    db.execute(
        "INSERT INTO project_ideas(id,project_id,title,problem_statement,target_users,proposed_solution,evidence_notes,source_url,created_by,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (idea_id, payload.project_id, payload.title, payload.problem_statement, payload.target_users, payload.proposed_solution, payload.evidence_notes, payload.source_url, auth.user.id, now, now),
    )
    audit.record(AuditEntry(actor=auth.user.id, action="idea.create", entity_type="project_idea", entity_id=idea_id))
    events.emit(channel="system", event_type="idea.created", payload={"idea_id": idea_id, "project_id": payload.project_id})
    return _get_idea(db, idea_id)


@router.get("")
def list_ideas(
    auth: AuthDep,
    db: DatabaseDep,
    project_id: str | None = None,
    status_filter: str | None = Query(default=None, alias="status", pattern="^(CAPTURED|REVIEWED|SELECTED|REJECTED|PROMOTED|ARCHIVED)$"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
) -> dict:
    clauses: list[str] = []
    params: list[object] = []
    if project_id is not None:
        _require_project(db, project_id)
        clauses.append("i.project_id=?")
        params.append(project_id)
    if status_filter:
        clauses.append("i.status=?")
        params.append(status_filter)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    total = db.fetch_one(f"SELECT COUNT(*) AS n FROM project_ideas i{where}", tuple(params))
    rows = db.fetch_all(
        f"{_SELECT}{where} ORDER BY i.updated_at DESC,i.id LIMIT ? OFFSET ?",
        (*params, limit, offset),
    )
    return {"items": [_read_idea(row) for row in rows], "total": int(total["n"] if total else 0), "limit": limit, "offset": offset}


@router.get("/{idea_id}")
def get_idea(idea_id: str, auth: AuthDep, db: DatabaseDep) -> dict:
    idea = _get_idea(db, idea_id)
    idea["review_history"] = _review_history(db, idea)
    return idea


@router.patch("/{idea_id}")
def update_idea(idea_id: str, payload: IdeaUpdate, auth: AuthDep, db: DatabaseDep, audit: AuditDep, events: EventsDep) -> dict:
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        return _get_idea(db, idea_id)
    required_fields = {"title", "problem_statement", "target_users", "proposed_solution", "evidence_notes"}
    if any(field in changes and changes[field] is None for field in required_fields):
        raise AppError("Idea text fields cannot be null", status_code=422, code="IDEA_FIELD_INVALID")
    if changes.get("project_id"):
        _require_project(db, changes["project_id"], active=True)
    current = _get_idea(db, idea_id)
    if current["status"] in _TERMINAL_STATUSES:
        raise ConflictError("This idea is closed and cannot be edited", code="IDEA_CLOSED")
    if not any(current[field] != value for field, value in changes.items()):
        return current
    now = utc_now_iso()
    with db.transaction() as conn:
        locked = conn.execute("SELECT status,content_revision FROM project_ideas WHERE id=?", (idea_id,)).fetchone()
        if locked is None:
            raise NotFoundError("Project idea not found", code="IDEA_NOT_FOUND")
        if locked["status"] in _TERMINAL_STATUSES:
            raise ConflictError("This idea is closed and cannot be edited", code="IDEA_CLOSED")
        assignments = [f"{field}=?" for field in changes]
        conn.execute(
            f"UPDATE project_ideas SET {','.join(assignments)},status='CAPTURED',content_revision=content_revision+1,decision_note='',decided_by=NULL,decided_at=NULL,updated_at=? WHERE id=?",
            (*changes.values(), now, idea_id),
        )
        new_revision = int(locked["content_revision"]) + 1
    audit.record(AuditEntry(actor=auth.user.id, action="idea.update", entity_type="project_idea", entity_id=idea_id, detail={"fields": sorted(changes)}))
    events.emit(channel="system", event_type="idea.updated", payload={"idea_id": idea_id, "content_revision": new_revision})
    return _get_idea(db, idea_id)


@router.post("/{idea_id}/reviews", status_code=status.HTTP_201_CREATED)
def review_idea(idea_id: str, payload: IdeaReviewCreate, auth: AuthDep, db: DatabaseDep, audit: AuditDep, events: EventsDep) -> dict:
    now, review_id = utc_now_iso(), new_id("review")
    with db.transaction() as conn:
        idea = conn.execute("SELECT status,content_revision FROM project_ideas WHERE id=?", (idea_id,)).fetchone()
        if idea is None:
            raise NotFoundError("Project idea not found", code="IDEA_NOT_FOUND")
        if idea["status"] in _TERMINAL_STATUSES:
            raise ConflictError("This idea cannot be reviewed in its current state", code="IDEA_CLOSED")
        revision = int(conn.execute("SELECT COALESCE(MAX(revision),0)+1 FROM project_idea_reviews WHERE idea_id=?", (idea_id,)).fetchone()[0])
        values = [getattr(payload, field) for field in _SCORE_FIELDS]
        score_percent = sum(values) * 4
        conn.execute(
            "INSERT INTO project_idea_reviews(id,idea_id,revision,idea_revision,problem_clarity,user_evidence,technical_feasibility,resource_fit,differentiation,rationale,reviewed_by,reviewed_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (review_id, idea_id, revision, int(idea["content_revision"]), *values, payload.rationale, auth.user.id, now),
        )
        conn.execute("UPDATE project_ideas SET status='REVIEWED',decision_note='',decided_by=NULL,decided_at=NULL,updated_at=? WHERE id=?", (now, idea_id))
    audit.record(AuditEntry(actor=auth.user.id, action="idea.review", entity_type="project_idea", entity_id=idea_id, detail={"review_id": review_id, "score_percent": score_percent}))
    events.emit(channel="system", event_type="idea.reviewed", payload={"idea_id": idea_id, "review_id": review_id, "score_percent": score_percent})
    return get_idea(idea_id, auth, db)


@router.post("/{idea_id}/decision")
def decide_idea(idea_id: str, payload: IdeaDecision, auth: AuthDep, db: DatabaseDep, audit: AuditDep, events: EventsDep) -> dict:
    current = _get_idea(db, idea_id)
    note = payload.note.strip()
    if current["status"] == payload.status and current["decision_note"] == note:
        return current
    if current["status"] in _TERMINAL_STATUSES:
        raise ConflictError("This idea is already closed", code="IDEA_CLOSED")
    if payload.status in {"SELECTED", "REJECTED"}:
        review = current["latest_review"]
        if current["status"] != "REVIEWED" or review is None or not review["is_current"]:
            raise ConflictError("Add a current evidence review before deciding this idea", code="IDEA_REVIEW_REQUIRED")
    now = utc_now_iso()
    with db.transaction() as conn:
        row = conn.execute("SELECT status FROM project_ideas WHERE id=?", (idea_id,)).fetchone()
        if row is None:
            raise NotFoundError("Project idea not found", code="IDEA_NOT_FOUND")
        if row["status"] in _TERMINAL_STATUSES:
            raise ConflictError("This idea is already closed", code="IDEA_CLOSED")
        conn.execute("UPDATE project_ideas SET status=?,decision_note=?,decided_by=?,decided_at=?,updated_at=? WHERE id=?", (payload.status, note, auth.user.id, now, now, idea_id))
    audit.record(AuditEntry(actor=auth.user.id, action="idea.decision", entity_type="project_idea", entity_id=idea_id, detail={"status": payload.status}))
    events.emit(channel="system", event_type="idea.decided", payload={"idea_id": idea_id, "status": payload.status})
    return _get_idea(db, idea_id)


@router.post("/{idea_id}/promote")
def promote_idea(idea_id: str, payload: IdeaPromotion, auth: AuthDep, db: DatabaseDep, audit: AuditDep, events: EventsDep) -> dict:
    now, plan_id = utc_now_iso(), new_id("plan")
    created = False
    with db.transaction() as conn:
        existing = conn.execute("SELECT id,project_id FROM project_plans WHERE source_idea_id=?", (idea_id,)).fetchone()
        if existing is not None:
            if existing["project_id"] != payload.project_id:
                raise ConflictError("This idea already produced a plan in another project", code="IDEA_PLAN_EXISTS")
            plan_id = str(existing["id"])
        else:
            idea = conn.execute("SELECT * FROM project_ideas WHERE id=?", (idea_id,)).fetchone()
            if idea is None:
                raise NotFoundError("Project idea not found", code="IDEA_NOT_FOUND")
            if idea["status"] != "SELECTED":
                raise ConflictError("Select the reviewed idea before promoting it", code="IDEA_NOT_SELECTED")
            review = conn.execute("SELECT * FROM project_idea_reviews WHERE idea_id=? ORDER BY revision DESC LIMIT 1", (idea_id,)).fetchone()
            if review is None or int(review["idea_revision"]) != int(idea["content_revision"]):
                raise ConflictError("Add a current evidence review before promoting this idea", code="IDEA_REVIEW_REQUIRED")
            project = conn.execute("SELECT id,status FROM projects WHERE id=?", (payload.project_id,)).fetchone()
            if project is None:
                raise NotFoundError("Project not found", code="PROJECT_NOT_FOUND")
            if project["status"] != "ACTIVE":
                raise ConflictError("Project is archived", code="PROJECT_ARCHIVED")
            if idea["project_id"] is not None and idea["project_id"] != payload.project_id:
                raise ConflictError("Project-scoped ideas can only promote into their own project", code="IDEA_PROJECT_MISMATCH")
            title = payload.title.strip() if payload.title else str(idea["title"])
            objective = payload.objective.strip() if payload.objective else str(idea["proposed_solution"] or idea["problem_statement"])
            if not title or not objective:
                raise AppError("A plan title and objective are required", status_code=422, code="IDEA_PLAN_INVALID")
            score = sum(int(review[field]) for field in _SCORE_FIELDS) * 4
            evaluation = f"User evidence review score: {score}/100.\n\n{review['rationale']}"
            conn.execute(
                "INSERT INTO project_plans(id,project_id,title,objective,evaluation,requirements,architecture,milestones,task_breakdown,created_by,created_at,updated_at,source_idea_id) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (plan_id, project["id"], title, objective, evaluation, json.dumps(payload.requirements), payload.architecture, json.dumps(payload.milestones), "[]", auth.user.id, now, now, idea_id),
            )
            conn.execute("UPDATE project_ideas SET status='PROMOTED',project_id=?,decided_by=?,decided_at=?,updated_at=? WHERE id=?", (payload.project_id, auth.user.id, now, now, idea_id))
            created = True
    if created:
        audit.record(AuditEntry(actor=auth.user.id, action="idea.promote", entity_type="project_idea", entity_id=idea_id, detail={"plan_id": plan_id, "project_id": payload.project_id}))
        events.emit(channel="system", event_type="idea.promoted", payload={"idea_id": idea_id, "plan_id": plan_id, "project_id": payload.project_id})
        events.emit(channel="system", event_type="plan.created", payload={"plan_id": plan_id, "project_id": payload.project_id, "source_idea_id": idea_id})
    return {"idea": _get_idea(db, idea_id), "plan_id": plan_id, "created": created}
