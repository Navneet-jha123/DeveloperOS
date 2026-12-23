"""Project planning, project memory and learning endpoints.

These endpoints store user-authored records locally. Planning does not claim to
generate AI output; the explicit handoff action creates ordinary engine tasks.
"""

from __future__ import annotations

import json
import hashlib
import re
from datetime import date, datetime, time, timezone
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.api.dependencies import AuditDep, AuthDep, DatabaseDep, EventsDep, ReminderServiceDep, TaskEngineDep, require_auth
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.utils import new_id, utc_now, utc_now_iso
from app.models.entities import AuditEntry
from app.schemas.task import TaskCreate
from app.schemas.task import TaskRead
from app.services.reminders import ReminderService
from app.services.learning import LearningReviewService, suggested_skill_level
from app.services.learning_resources import (
    get_learning_exercise,
    learning_exercise_matches_skill,
    recommend_learning_exercises,
    recommend_learning_resources,
    search_learning_exercises,
    search_learning_resources,
)
from app.task_engine.state_machine import allowed_transitions

router = APIRouter(tags=["ecosystem"], dependencies=[Depends(require_auth)])


class PlanTask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=8000)
    priority: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "MEDIUM"
    dependencies: list[int] = Field(default_factory=list, max_length=200)


class PlanCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    objective: str = Field(min_length=1, max_length=8000)
    evaluation: str = Field(default="", max_length=8000)
    requirements: list[str] = Field(default_factory=list, max_length=100)
    architecture: str = Field(default="", max_length=12000)
    milestones: list[str] = Field(default_factory=list, max_length=100)
    tasks: list[PlanTask] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def validate_task_graph(self):
        _validate_plan_tasks(self.tasks)
        return self


class PlanUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=200)
    objective: str | None = Field(default=None, min_length=1, max_length=8000)
    evaluation: str | None = Field(default=None, max_length=8000)
    requirements: list[str] | None = Field(default=None, max_length=100)
    architecture: str | None = Field(default=None, max_length=12000)
    milestones: list[str] | None = Field(default=None, max_length=100)
    tasks: list[PlanTask] | None = Field(default=None, max_length=200)
    status: Literal["DRAFT", "ACTIVE", "COMPLETED", "ARCHIVED"] | None = None

    @model_validator(mode="after")
    def validate_task_graph(self):
        if self.tasks is not None:
            _validate_plan_tasks(self.tasks)
        return self


class PlanRequirementAnswers(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answers: dict[str, str] = Field(default_factory=dict, max_length=10)

    @field_validator("answers")
    @classmethod
    def validate_answers(cls, value: dict[str, str]) -> dict[str, str]:
        allowed = {item["id"] for item in PLAN_REQUIREMENT_QUESTIONS}
        unknown = set(value) - allowed
        if unknown:
            raise ValueError(f"Unknown requirement question IDs: {', '.join(sorted(unknown))}")
        cleaned: dict[str, str] = {}
        for question_id, answer in value.items():
            answer = answer.strip()
            if len(answer) > 4000:
                raise ValueError(f"Answer for {question_id} exceeds 4000 characters")
            if answer:
                cleaned[question_id] = answer
        return cleaned


PLAN_REQUIREMENT_QUESTIONS = (
    {"id": "problem", "label": "Problem", "prompt": "What user or project problem should this plan solve?", "required": True},
    {"id": "users", "label": "Users", "prompt": "Who will use it, and what do they need?", "required": True},
    {"id": "outcomes", "label": "Outcomes", "prompt": "What observable outcome defines success?", "required": True},
    {"id": "flows", "label": "Workflows", "prompt": "Which user workflows must the solution support?", "required": False},
    {"id": "data", "label": "Data", "prompt": "What data is created or changed, and who owns it?", "required": False},
    {"id": "integrations", "label": "Integrations", "prompt": "Which local tools, APIs, or files must it connect to?", "required": False},
    {"id": "constraints", "label": "Constraints", "prompt": "What platform, budget, timeline, accessibility, or offline constraints apply?", "required": False},
    {"id": "security", "label": "Security", "prompt": "What privacy, authentication, permission, or retention rules apply?", "required": False},
    {"id": "acceptance", "label": "Acceptance", "prompt": "What conditions must pass before this plan is accepted?", "required": True},
    {"id": "out_of_scope", "label": "Out of scope", "prompt": "What should this plan intentionally leave out?", "required": False},
)


def _validate_plan_tasks(tasks: list[PlanTask]) -> None:
    count = len(tasks)
    graph: dict[int, list[int]] = {}
    for index, task in enumerate(tasks):
        dependencies = task.dependencies
        if len(set(dependencies)) != len(dependencies):
            raise ValueError(f"Task {index + 1} has duplicate dependencies")
        if any(dependency < 0 or dependency >= count or dependency == index for dependency in dependencies):
            raise ValueError(f"Task {index + 1} references an invalid dependency index")
        graph[index] = dependencies
    visiting: set[int] = set()
    visited: set[int] = set()
    def visit(node: int) -> None:
        if node in visiting:
            raise ValueError("Task dependencies cannot contain a cycle")
        if node in visited:
            return
        visiting.add(node)
        for dependency in graph[node]:
            visit(dependency)
        visiting.remove(node)
        visited.add(node)
    for index in range(count):
        visit(index)


class MemoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["NOTE", "DECISION", "ARCHITECTURE", "REFERENCE"]
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=12000)
    tags: list[str] = Field(default_factory=list, max_length=40)
    source_uri: str | None = Field(default=None, max_length=2048)


class MemoryImportProject(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=100)
    key: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=200)


class MemoryImportEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=100)
    # Version-2 exports created before migration 36 omitted this redundant
    # field; the envelope still identifies their source project.
    project_id: str | None = Field(default=None, min_length=1, max_length=100)
    kind: Literal["NOTE", "DECISION", "ARCHITECTURE", "REFERENCE"]
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=12000)
    tags: list[str] = Field(default_factory=list, max_length=40)
    source_uri: str | None = Field(default=None, max_length=2048)
    created_by: str = Field(min_length=1, max_length=200)
    created_at: str = Field(min_length=1, max_length=64)
    updated_at: str = Field(min_length=1, max_length=64)
    archived_at: str | None = Field(default=None, max_length=64)


class MemoryImportRevision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int = Field(ge=1)
    memory_id: str = Field(min_length=1, max_length=100)
    project_id: str = Field(min_length=1, max_length=100)
    revision: int = Field(ge=1)
    change_type: Literal["BASELINE", "CREATED", "UPDATED", "ARCHIVED"]
    kind: Literal["NOTE", "DECISION", "ARCHITECTURE", "REFERENCE"]
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=12000)
    tags: list[str] = Field(default_factory=list, max_length=40)
    source_uri: str | None = Field(default=None, max_length=2048)
    archived_at: str | None = Field(default=None, max_length=64)
    actor: str = Field(min_length=1, max_length=200)
    recorded_at: str = Field(min_length=1, max_length=64)


class ProjectMemoryImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["developer-os-project-memory"]
    version: Literal[2]
    project: MemoryImportProject
    entries: list[MemoryImportEntry] = Field(max_length=1000)
    history: list[MemoryImportRevision] = Field(max_length=2000)
    filename: str | None = Field(default=None, max_length=180)

    @model_validator(mode="after")
    def validate_history(self):
        entry_by_id = {entry.id: entry for entry in self.entries}
        if len(entry_by_id) != len(self.entries):
            raise ValueError("Memory export contains duplicate entry IDs")
        revisions: dict[str, list[MemoryImportRevision]] = {key: [] for key in entry_by_id}
        seen: set[tuple[str, int]] = set()
        for item in self.history:
            if item.project_id != self.project.id:
                raise ValueError("Memory history references a different source project")
            if item.memory_id not in revisions:
                raise ValueError("Memory history references an entry missing from the export")
            key = (item.memory_id, item.revision)
            if key in seen:
                raise ValueError("Memory export contains duplicate revision numbers")
            seen.add(key)
            revisions[item.memory_id].append(item)

        current_fields = ("kind", "title", "content", "tags", "source_uri", "archived_at")
        for entry in self.entries:
            if entry.project_id is not None and entry.project_id != self.project.id:
                raise ValueError("Memory entry references a different source project")
            snapshots = sorted(revisions[entry.id], key=lambda item: item.revision)
            if not snapshots or [item.revision for item in snapshots] != list(range(1, len(snapshots) + 1)):
                raise ValueError("Every memory entry must have a complete revision history")
            if snapshots[0].change_type not in ("BASELINE", "CREATED"):
                raise ValueError("The first memory revision must establish the record")
            if any(item.change_type == "BASELINE" for item in snapshots[1:]):
                raise ValueError("A baseline revision can appear only at the start")
            if any(getattr(snapshots[-1], field) != getattr(entry, field) for field in current_fields):
                raise ValueError("The latest memory revision must match the current entry")
        if set(revisions) != set(entry_by_id):
            raise ValueError("Memory history references an unknown entry")
        return self


class SkillCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    project_id: str | None = None
    level: int = Field(default=0, ge=0, le=5)
    notes: str = Field(default="", max_length=4000)


class LearningPlanCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    objective: str = Field(min_length=1, max_length=4000)
    project_id: str | None = None
    skill_id: str | None = None
    target_date: date | None = None


class LearningPlanUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=200)
    objective: str | None = Field(default=None, min_length=1, max_length=4000)
    status: Literal["ACTIVE", "PAUSED", "COMPLETED", "ARCHIVED"] | None = None
    target_date: date | None = None


class StepCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    resource_url: str | None = Field(default=None, max_length=2048)
    due_at: date | None = None

    @field_validator("resource_url")
    @classmethod
    def validate_resource_url(cls, value: str | None) -> str | None:
        return _https_resource_url(value)


class StepUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    resource_url: str | None = Field(default=None, max_length=2048)
    due_at: date | None = None
    status: Literal["TODO", "IN_PROGRESS", "COMPLETED", "SKIPPED"] | None = None

    @field_validator("resource_url")
    @classmethod
    def validate_resource_url(cls, value: str | None) -> str | None:
        return _https_resource_url(value)


def _https_resource_url(value: str | None) -> str | None:
    if value is None or not value.strip():
        return value
    parsed = urlsplit(value.strip())
    if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Learning resource links must be HTTPS URLs without embedded credentials")
    return value.strip()


class LearningRevisionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    skill_id: str = Field(min_length=1, max_length=80)
    plan_id: str | None = Field(default=None, max_length=80)
    step_id: str | None = Field(default=None, max_length=80)
    title: str = Field(min_length=1, max_length=200)
    due_at: date
    notes: str = Field(default="", max_length=4000)


class LearningRevisionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["COMPLETED", "SKIPPED"]
    notes: str | None = Field(default=None, max_length=4000)


class LearningAssessmentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    skill_id: str = Field(min_length=1, max_length=80)
    plan_id: str | None = Field(default=None, max_length=80)
    task_id: str | None = Field(default=None, max_length=80)
    score: int = Field(ge=0, le=100)
    summary: str = Field(min_length=1, max_length=4000)


def _json(value: str, fallback: Any) -> Any:
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def _row(row: Any, fields: tuple[str, ...] = ()) -> dict[str, Any]:
    result = dict(row)
    for key in fields:
        result[key] = _json(result[key], [])
    return result


def _append_memory_revision(conn: Any, entry: Any, change_type: str, actor: str, recorded_at: str) -> int:
    revision = int(conn.execute(
        "SELECT COALESCE(MAX(revision),0)+1 FROM project_memory_revisions WHERE memory_id=?",
        (entry["id"],),
    ).fetchone()[0])
    conn.execute(
        "INSERT INTO project_memory_revisions(memory_id,project_id,revision,change_type,kind,title,content,tags,source_uri,archived_at,actor,recorded_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (entry["id"], entry["project_id"], revision, change_type, entry["kind"], entry["title"], entry["content"], entry["tags"], entry["source_uri"], entry["archived_at"], actor, recorded_at),
    )
    return revision


def _project(db: Any, project_id: str) -> None:
    if not db.fetch_one("SELECT id FROM projects WHERE id=?", (project_id,)):
        raise NotFoundError("Project not found", code="PROJECT_NOT_FOUND")


@router.post("/projects/{project_id}/plans", status_code=status.HTTP_201_CREATED)
def create_plan(project_id: str, payload: PlanCreate, auth: AuthDep, db: DatabaseDep, events: EventsDep):
    _project(db, project_id)
    now, plan_id = utc_now_iso(), new_id("plan")
    db.execute(
        "INSERT INTO project_plans(id,project_id,title,objective,evaluation,requirements,architecture,milestones,task_breakdown,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (plan_id, project_id, payload.title.strip(), payload.objective.strip(), payload.evaluation, json.dumps(payload.requirements), payload.architecture, json.dumps(payload.milestones), json.dumps([task.model_dump(mode="json") for task in payload.tasks]), auth.user.id, now, now),
    )
    events.emit(channel="system", event_type="plan.created", payload={"plan_id": plan_id, "project_id": project_id})
    return get_plan(plan_id, db)


@router.get("/projects/{project_id}/plans")
def list_plans(project_id: str, db: DatabaseDep):
    _project(db, project_id)
    rows = db.fetch_all("SELECT * FROM project_plans WHERE project_id=? ORDER BY updated_at DESC", (project_id,))
    return [_row(row, ("requirements", "milestones", "task_breakdown")) for row in rows]


@router.get("/plans/{plan_id}")
def get_plan(plan_id: str, db: DatabaseDep):
    row = db.fetch_one("SELECT * FROM project_plans WHERE id=?", (plan_id,))
    if row is None:
        raise NotFoundError("Plan not found", code="PLAN_NOT_FOUND")
    plan = _row(row, ("requirements", "milestones", "task_breakdown"))
    plan["progress"] = _plan_progress(db, plan)
    return plan


def _plan_requirement_state(plan_id: str, db: Any) -> dict[str, Any]:
    plan = db.fetch_one("SELECT id FROM project_plans WHERE id=?", (plan_id,))
    if plan is None:
        raise NotFoundError("Plan not found", code="PLAN_NOT_FOUND")
    rows = db.fetch_all(
        "SELECT question_id,answer FROM project_plan_requirement_answers WHERE plan_id=?",
        (plan_id,),
    )
    answers = {str(row["question_id"]): str(row["answer"]) for row in rows}
    required = [item["id"] for item in PLAN_REQUIREMENT_QUESTIONS if item["required"]]
    remaining = [question_id for question_id in required if question_id not in answers]
    return {
        "plan_id": plan_id,
        "guide_version": 1,
        "questions": [dict(item) for item in PLAN_REQUIREMENT_QUESTIONS],
        "answers": answers,
        "answered_count": len(answers),
        "required_count": len(required),
        "remaining_required": remaining,
        "complete": not remaining,
    }


@router.get("/plans/{plan_id}/requirements")
def get_plan_requirements(plan_id: str, db: DatabaseDep) -> dict[str, Any]:
    """Return the fixed requirements guide and this plan's saved answers."""
    return _plan_requirement_state(plan_id, db)


@router.put("/plans/{plan_id}/requirements")
def save_plan_requirements(
    plan_id: str,
    payload: PlanRequirementAnswers,
    auth: AuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
) -> dict[str, Any]:
    """Replace the guided answers; audit/events carry counts, never answer text."""
    now = utc_now_iso()
    changed = False
    with db.transaction() as conn:
        if conn.execute("SELECT 1 FROM project_plans WHERE id=?", (plan_id,)).fetchone() is None:
            raise NotFoundError("Plan not found", code="PLAN_NOT_FOUND")
        current = {
            str(row["question_id"]): str(row["answer"])
            for row in conn.execute(
                "SELECT question_id,answer FROM project_plan_requirement_answers WHERE plan_id=?",
                (plan_id,),
            ).fetchall()
        }
        changed = current != payload.answers
        if changed:
            conn.execute("UPDATE project_plans SET updated_at=? WHERE id=?", (now, plan_id))
            conn.execute("DELETE FROM project_plan_requirement_answers WHERE plan_id=?", (plan_id,))
            for question in PLAN_REQUIREMENT_QUESTIONS:
                answer = payload.answers.get(question["id"])
                if answer is not None:
                    conn.execute(
                        "INSERT INTO project_plan_requirement_answers "
                        "(plan_id,question_id,answer,updated_by,updated_at) VALUES(?,?,?,?,?)",
                        (plan_id, question["id"], answer, auth.user.id, now),
                    )

    state = _plan_requirement_state(plan_id, db)
    if changed:
        audit.record(AuditEntry(
            actor=auth.user.id,
            action="plan.requirements.update",
            entity_type="project_plan",
            entity_id=plan_id,
            detail={"answered_count": state["answered_count"], "complete": state["complete"]},
        ))
        events.emit(
            channel="system",
            event_type="plan.requirements.updated",
            payload={"plan_id": plan_id, "answered_count": state["answered_count"], "complete": state["complete"]},
        )
    return {**state, "changed": changed}


def _plan_progress(db: Any, plan: dict[str, Any]) -> dict[str, Any]:
    """Roll up current task-engine state for the plan's ordered breakdown."""
    linked = db.fetch_all(
        "SELECT id,title,status,priority,metadata,created_at,updated_at FROM tasks "
        "WHERE project_id=? AND json_extract(metadata,'$.plan_id')=?",
        (plan["project_id"], plan["id"]),
    )
    by_ordinal: dict[int, dict[str, Any]] = {}
    for row in linked:
        try:
            metadata = json.loads(row["metadata"] or "{}")
            ordinal = metadata.get("ordinal")
        except (TypeError, ValueError):
            continue
        if isinstance(ordinal, int) and not isinstance(ordinal, bool) and ordinal >= 0:
            by_ordinal[ordinal] = {**dict(row), "metadata_value": metadata}

    breakdown = plan.get("task_breakdown") or []
    items: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for ordinal, spec in enumerate(breakdown):
        task = by_ordinal.get(ordinal)
        dependencies = spec.get("dependencies", []) if isinstance(spec, dict) else []
        blockers = []
        for dependency in dependencies:
            prerequisite = by_ordinal.get(dependency) if isinstance(dependency, int) else None
            if prerequisite is None or prerequisite["status"] != "COMPLETED":
                blockers.append({
                    "ordinal": dependency,
                    "task_id": prerequisite["id"] if prerequisite else None,
                    "title": prerequisite["title"] if prerequisite else None,
                    "status": prerequisite["status"] if prerequisite else "NOT_HANDED_OFF",
                })
        task_status = task["status"] if task else "NOT_HANDED_OFF"
        if task:
            counts[task_status] = counts.get(task_status, 0) + 1
        items.append({
            "ordinal": ordinal,
            "title": str(spec.get("title", ""))[:200] if isinstance(spec, dict) else "",
            "priority": spec.get("priority", "MEDIUM") if isinstance(spec, dict) else "MEDIUM",
            "status": task_status,
            "task_id": task["id"] if task else None,
            "updated_at": task["updated_at"] if task else None,
            "blocked": bool(blockers),
            "blocked_by": blockers,
        })

    total = len(items)
    completed = counts.get("COMPLETED", 0)
    linked_count = len(by_ordinal)
    phase = (
        "NOT_STARTED" if total == 0 or linked_count == 0
        else "COMPLETED" if completed == total
        else "IN_PROGRESS"
    )
    return {
        "phase": phase,
        "handed_off": bool(plan.get("task_breakdown_locked")),
        "total": total,
        "linked": linked_count,
        "completed": completed,
        "completion_percent": round(completed * 100 / total) if total else 0,
        "blocked": sum(1 for item in items if item["blocked"]),
        "by_status": counts,
        "items": items,
    }


@router.get("/plans/{plan_id}/progress")
def get_plan_progress(plan_id: str, db: DatabaseDep):
    plan = get_plan(plan_id, db)
    return {"plan_id": plan_id, **plan["progress"]}


def _plan_roadmap_stage_map(breakdown: list[Any]) -> dict[int, int]:
    """Return deterministic topological layers for the saved task DAG."""
    count = len(breakdown)
    dependencies: dict[int, list[int]] = {}
    for ordinal, spec in enumerate(breakdown):
        raw = spec.get("dependencies", []) if isinstance(spec, dict) else []
        raw_dependencies = raw if isinstance(raw, list) else []
        dependencies[ordinal] = [
            item for item in raw_dependencies
            if isinstance(item, int)
            and not isinstance(item, bool)
            and 0 <= item < count
        ]

    remaining = set(range(count))
    stages: dict[int, int] = {}
    while remaining:
        ready = [
            ordinal
            for ordinal in sorted(remaining)
            if all(dependency not in remaining for dependency in dependencies[ordinal])
        ]
        if not ready:
            raise ConflictError(
                "Saved plan dependencies cannot be ordered safely",
                code="PLAN_DEPENDENCIES_UNORDERABLE",
            )
        for ordinal in ready:
            stages[ordinal] = 1 + max(
                (stages[dependency] for dependency in dependencies[ordinal]),
                default=0,
            )
            remaining.remove(ordinal)
    return stages


@router.get("/plans/{plan_id}/roadmap")
def get_plan_roadmap(plan_id: str, db: DatabaseDep) -> dict[str, Any]:
    """Project user-authored dependency and task state into ordered stages."""
    plan = get_plan(plan_id, db)
    breakdown = plan["task_breakdown"]
    stage_by_ordinal = _plan_roadmap_stage_map(breakdown)
    items = [
        {**item, "stage": stage_by_ordinal[item["ordinal"]]}
        for item in plan["progress"]["items"]
    ]
    grouped: dict[int, list[dict[str, Any]]] = {}
    for item in items:
        grouped.setdefault(item["stage"], []).append(item)
    stages = [
        {
            "stage": stage,
            "title": f"Stage {stage}",
            "items": grouped[stage],
            "total": len(grouped[stage]),
            "blocked": sum(1 for item in grouped[stage] if item["blocked"]),
        }
        for stage in sorted(grouped)
    ]
    return {
        "plan_id": plan_id,
        "project_id": plan["project_id"],
        "generated_at": utc_now_iso(),
        "basis": "saved_task_dependencies",
        "timeline_estimate": None,
        "saved_milestones": plan["milestones"],
        "total": len(items),
        "stage_count": len(stages),
        "stages": stages,
    }


@router.patch("/plans/{plan_id}")
def update_plan(plan_id: str, payload: PlanUpdate, db: DatabaseDep, events: EventsDep):
    row = db.fetch_one("SELECT * FROM project_plans WHERE id=?", (plan_id,))
    if row is None:
        raise NotFoundError("Plan not found", code="PLAN_NOT_FOUND")
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        return get_plan(plan_id, db)
    if row["task_breakdown_locked"] and "tasks" in changes:
        raise ConflictError("Task breakdown is locked after handoff", code="PLAN_BREAKDOWN_LOCKED")
    fields = {"tasks": "task_breakdown"}
    values = [json.dumps([item.model_dump(mode="json") if isinstance(item, PlanTask) else item for item in v]) if k in {"requirements", "milestones", "tasks"} else v for k, v in changes.items()]
    names = [fields.get(k, k) for k in changes]
    values.append(utc_now_iso())
    db.execute(f"UPDATE project_plans SET {','.join(f'{name}=?' for name in names)},updated_at=? WHERE id=?", (*values, plan_id))
    events.emit(channel="system", event_type="plan.updated", payload={"plan_id": plan_id})
    return get_plan(plan_id, db)


@router.post("/plans/{plan_id}/handoff")
def handoff_plan(plan_id: str, db: DatabaseDep, engine: TaskEngineDep, events: EventsDep):
    plan = get_plan(plan_id, db)
    breakdown = plan["task_breakdown"]
    if not breakdown:
        raise ConflictError("Add at least one task to the breakdown before handoff", code="EMPTY_PLAN_BREAKDOWN")
    results = []
    for index, item in enumerate(breakdown):
        if not isinstance(item, dict) or not str(item.get("title", "")).strip():
            raise ConflictError("Every task needs a title", code="INVALID_PLAN_BREAKDOWN")
        key = f"{plan_id}:{index}"
        existing = db.fetch_one("SELECT * FROM tasks WHERE json_extract(metadata,'$.plan_step_key')=?", (key,))
        if existing:
            results.append(dict(existing))
            continue
        task = engine.create(plan["project_id"], TaskCreate(title=str(item["title"])[:200], description=str(item.get("description", ""))[:8000], priority=item.get("priority", "MEDIUM"), metadata={"plan_id": plan_id, "plan_step_key": key, "ordinal": index, "depends_on_plan_steps": item.get("dependencies", [])}))
        results.append({"id": task.id, "title": task.title, "status": task.status, "priority": task.priority, "depends_on_plan_steps": item.get("dependencies", [])})
    db.execute("UPDATE project_plans SET task_breakdown_locked=1,status='ACTIVE',updated_at=? WHERE id=?", (utc_now_iso(), plan_id))
    events.emit(channel="system", event_type="plan.handed_off", payload={"plan_id": plan_id, "task_ids": [row["id"] for row in results]})
    return {"plan_id": plan_id, "tasks": results}


@router.post("/projects/{project_id}/memory", status_code=status.HTTP_201_CREATED)
def create_memory(project_id: str, payload: MemoryCreate, auth: AuthDep, db: DatabaseDep, events: EventsDep):
    _project(db, project_id)
    now, memory_id = utc_now_iso(), new_id("mem")
    with db.transaction() as conn:
        conn.execute("INSERT INTO project_memory(id,project_id,kind,title,content,tags,source_uri,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)", (memory_id, project_id, payload.kind, payload.title.strip(), payload.content, json.dumps(payload.tags), payload.source_uri, auth.user.id, now, now))
        entry = conn.execute("SELECT * FROM project_memory WHERE id=?", (memory_id,)).fetchone()
        _append_memory_revision(conn, entry, "CREATED", auth.user.id, now)
    events.emit(channel="system", event_type="memory.created", payload={"memory_id": memory_id, "project_id": project_id})
    return get_memory(memory_id, db)


@router.get("/projects/{project_id}/memory/export")
def export_project_memory(project_id: str, db: DatabaseDep):
    """Export one project's knowledge records, including archived entries."""
    project = db.fetch_one("SELECT id,key,name FROM projects WHERE id=?", (project_id,))
    if project is None:
        raise NotFoundError("Project not found", code="PROJECT_NOT_FOUND")
    rows = db.fetch_all(
        "SELECT id,project_id,kind,title,content,tags,source_uri,created_by,created_at,updated_at,archived_at "
        "FROM project_memory WHERE project_id=? ORDER BY created_at,id",
        (project_id,),
    )
    history = db.fetch_all(
        "SELECT id,memory_id,project_id,revision,change_type,kind,title,content,tags,source_uri,archived_at,actor,recorded_at "
        "FROM project_memory_revisions WHERE project_id=? ORDER BY memory_id,revision",
        (project_id,),
    )
    safe_key = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(project["key"])).strip("-") or "project"
    return {
        "format": "developer-os-project-memory",
        "version": 2,
        "project": {"id": project["id"], "key": project["key"], "name": project["name"]},
        "entries": [_row(row, ("tags",)) for row in rows],
        "history": [_row(row, ("tags",)) for row in history],
        "filename": f"{safe_key}-memory.json",
    }


@router.post("/projects/{project_id}/memory/import")
def import_project_memory(
    project_id: str,
    payload: ProjectMemoryImport,
    auth: AuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
) -> dict[str, Any]:
    """Restore a validated v2 export without overwriting destination records."""
    package = payload.model_dump(mode="json")
    content = json.dumps(
        {"entries": package["entries"], "history": package["history"]},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(content) > 32 * 1024 * 1024:
        raise AppError(
            "Project memory import exceeds the 32 MiB limit",
            status_code=413,
            code="MEMORY_IMPORT_TOO_LARGE",
        )
    digest = hashlib.sha256(content).hexdigest()
    id_map = {item.id: new_id("mem") for item in payload.entries}
    now = utc_now_iso()
    already_imported = False

    with db.transaction() as conn:
        if conn.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone() is None:
            raise NotFoundError("Project not found", code="PROJECT_NOT_FOUND")
        previous = conn.execute(
            "SELECT id,entry_count,history_count,id_map FROM project_memory_imports "
            "WHERE project_id=? AND sha256=?",
            (project_id, digest),
        ).fetchone()
        if previous is not None:
            result = {
                "project_id": project_id,
                "import_id": previous["id"],
                "entry_count": int(previous["entry_count"]),
                "history_count": int(previous["history_count"]),
                "id_map": json.loads(previous["id_map"]),
                "already_imported": True,
            }
            already_imported = True
        else:
            for item in payload.entries:
                conn.execute(
                    "INSERT INTO project_memory "
                    "(id,project_id,kind,title,content,tags,source_uri,created_by,created_at,updated_at,archived_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        id_map[item.id], project_id, item.kind, item.title, item.content,
                        json.dumps(item.tags, ensure_ascii=False), item.source_uri,
                        item.created_by, item.created_at, item.updated_at, item.archived_at,
                    ),
                )
            for item in payload.history:
                conn.execute(
                    "INSERT INTO project_memory_revisions "
                    "(memory_id,project_id,revision,change_type,kind,title,content,tags,source_uri,archived_at,actor,recorded_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        id_map[item.memory_id], project_id, item.revision, item.change_type,
                        item.kind, item.title, item.content,
                        json.dumps(item.tags, ensure_ascii=False), item.source_uri,
                        item.archived_at, item.actor, item.recorded_at,
                    ),
                )
            import_id = new_id("mim")
            conn.execute(
                "INSERT INTO project_memory_imports "
                "(id,project_id,sha256,entry_count,history_count,id_map,imported_by,imported_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    import_id, project_id, digest, len(payload.entries), len(payload.history),
                    json.dumps(id_map, sort_keys=True), auth.user.id, now,
                ),
            )
            result = {
                "project_id": project_id,
                "import_id": import_id,
                "entry_count": len(payload.entries),
                "history_count": len(payload.history),
                "id_map": id_map,
                "already_imported": False,
            }

    if not already_imported:
        audit.record(AuditEntry(
            actor=auth.user.id,
            action="memory.import",
            entity_type="project_memory_import",
            entity_id=result["import_id"],
            detail={"project_id": project_id, "entry_count": result["entry_count"], "history_count": result["history_count"]},
        ))
        events.emit(
            channel="system",
            event_type="memory.imported",
            payload={"project_id": project_id, "entry_count": result["entry_count"], "history_count": result["history_count"]},
        )
    return result


@router.get("/projects/{project_id}/memory")
def list_memory(project_id: str, db: DatabaseDep, q: str | None = Query(default=None, max_length=200), include_archived: bool = False):
    _project(db, project_id)
    clauses, params = ["project_id=?"], [project_id]
    if not include_archived:
        clauses.append("archived_at IS NULL")
    if q:
        clauses.append("(title LIKE ? OR content LIKE ?)")
        params.extend([f"%{q}%", f"%{q}%"])
    rows = db.fetch_all(f"SELECT * FROM project_memory WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC", tuple(params))
    return [_row(row, ("tags",)) for row in rows]


@router.get("/memory/{memory_id}")
def get_memory(memory_id: str, db: DatabaseDep):
    row = db.fetch_one("SELECT * FROM project_memory WHERE id=?", (memory_id,))
    if row is None:
        raise NotFoundError("Memory entry not found", code="MEMORY_NOT_FOUND")
    return _row(row, ("tags",))


@router.get("/memory/{memory_id}/history")
def memory_history(
    memory_id: str,
    db: DatabaseDep,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    if db.fetch_one("SELECT id FROM project_memory WHERE id=?", (memory_id,)) is None:
        raise NotFoundError("Memory entry not found", code="MEMORY_NOT_FOUND")
    count = db.fetch_one("SELECT COUNT(*) AS n FROM project_memory_revisions WHERE memory_id=?", (memory_id,))
    rows = db.fetch_all(
        "SELECT id,memory_id,project_id,revision,change_type,kind,title,content,tags,source_uri,archived_at,actor,recorded_at "
        "FROM project_memory_revisions WHERE memory_id=? ORDER BY revision LIMIT ? OFFSET ?",
        (memory_id, limit, offset),
    )
    return {"items": [_row(row, ("tags",)) for row in rows], "total": int(count["n"]) if count else 0, "limit": limit, "offset": offset}
@router.patch("/memory/{memory_id}")
def update_memory(memory_id: str, payload: MemoryCreate, auth: AuthDep, db: DatabaseDep, events: EventsDep):
    data = payload.model_dump()
    tags = json.dumps(data["tags"])
    now = utc_now_iso()
    changed = False
    with db.transaction() as conn:
        previous = conn.execute("SELECT * FROM project_memory WHERE id=?", (memory_id,)).fetchone()
        if previous is None:
            raise NotFoundError("Memory entry not found", code="MEMORY_NOT_FOUND")
        values = (data["kind"], data["title"].strip(), data["content"], tags, data["source_uri"])
        old_values = (previous["kind"], previous["title"], previous["content"], previous["tags"], previous["source_uri"])
        if values != old_values:
            conn.execute("UPDATE project_memory SET kind=?,title=?,content=?,tags=?,source_uri=?,updated_at=? WHERE id=?", (*values, now, memory_id))
            current = conn.execute("SELECT * FROM project_memory WHERE id=?", (memory_id,)).fetchone()
            _append_memory_revision(conn, current, "UPDATED", auth.user.id, now)
            changed = True
    if changed:
        events.emit(channel="system", event_type="memory.updated", payload={"memory_id": memory_id})
    return get_memory(memory_id, db)


@router.post("/memory/{memory_id}/archive")
def archive_memory(memory_id: str, auth: AuthDep, db: DatabaseDep, events: EventsDep):
    now = utc_now_iso()
    archived = False
    with db.transaction() as conn:
        previous = conn.execute("SELECT * FROM project_memory WHERE id=?", (memory_id,)).fetchone()
        if previous is None:
            raise NotFoundError("Memory entry not found", code="MEMORY_NOT_FOUND")
        if previous["archived_at"] is None:
            conn.execute("UPDATE project_memory SET archived_at=?,updated_at=? WHERE id=?", (now, now, memory_id))
            current = conn.execute("SELECT * FROM project_memory WHERE id=?", (memory_id,)).fetchone()
            _append_memory_revision(conn, current, "ARCHIVED", auth.user.id, now)
            archived = True
    if archived:
        events.emit(channel="system", event_type="memory.archived", payload={"memory_id": memory_id})
    return get_memory(memory_id, db)


@router.get("/learning/skills")
def list_skills(db: DatabaseDep, project_id: str | None = None):
    if project_id:
        _project(db, project_id)
        rows = db.fetch_all("SELECT * FROM learning_skills WHERE project_id=? OR project_id IS NULL ORDER BY name", (project_id,))
    else:
        rows = db.fetch_all("SELECT * FROM learning_skills ORDER BY name")
    return [dict(row) for row in rows]


@router.get("/learning/resources")
def list_learning_resources(
    query: str | None = Query(default=None, max_length=100),
    skill: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=25, ge=1, le=50),
    offset: int = Query(default=0, ge=0, le=500),
) -> dict[str, Any]:
    """Search the checked-in free-resource index without contacting providers."""
    matches = search_learning_resources(query=query, skill=skill)
    return {
        "catalog_version": 1,
        "catalog_checked_on": "2026-12-16",
        "query": (query or "").strip(),
        "skill": (skill or "").strip(),
        "items": matches[offset : offset + limit],
        "total": len(matches),
        "limit": limit,
        "offset": offset,
    }


@router.get("/learning/resources/recommended")
def recommended_learning_resources(
    auth: AuthDep,
    db: DatabaseDep,
    project_id: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=25, ge=1, le=50),
    offset: int = Query(default=0, ge=0, le=500),
) -> dict[str, Any]:
    """Rank only checked-in resources matching actual tracked skills."""
    if project_id:
        _project(db, project_id)
        rows = db.fetch_all(
            "SELECT s.id,s.name,s.level,"
            "(SELECT a.score FROM learning_assessments a WHERE a.skill_id=s.id "
            "ORDER BY a.assessed_at DESC,a.id DESC LIMIT 1) AS latest_score "
            "FROM learning_skills s WHERE s.project_id=? OR s.project_id IS NULL ORDER BY s.name,s.id",
            (project_id,),
        )
    else:
        rows = db.fetch_all(
            "SELECT s.id,s.name,s.level,"
            "(SELECT a.score FROM learning_assessments a WHERE a.skill_id=s.id "
            "ORDER BY a.assessed_at DESC,a.id DESC LIMIT 1) AS latest_score "
            "FROM learning_skills s ORDER BY s.name,s.id"
        )
    skills = [dict(row) for row in rows]
    matches = recommend_learning_resources(skills)
    return {
        "catalog_version": 1,
        "catalog_checked_on": "2026-12-16",
        "personalized": bool(skills),
        "basis": "saved_skill_names_levels_and_latest_assessment_scores",
        "project_id": project_id,
        "items": matches[offset : offset + limit],
        "total": len(matches),
        "limit": limit,
        "offset": offset,
    }


@router.get("/learning/exercises")
def list_learning_exercises(
    query: str | None = Query(default=None, max_length=100),
    skill: str | None = Query(default=None, max_length=64),
    level: int | None = Query(default=None, ge=0, le=5),
    limit: int = Query(default=25, ge=1, le=50),
    offset: int = Query(default=0, ge=0, le=500),
) -> dict[str, Any]:
    """Search the local authored practice bank without provider calls."""
    matches = search_learning_exercises(query=query, skill=skill, level=level)
    return {
        "catalog_version": 1,
        "personalized": False,
        "query": (query or "").strip(),
        "skill": (skill or "").strip(),
        "level": level,
        "items": matches[offset : offset + limit],
        "total": len(matches),
        "limit": limit,
        "offset": offset,
    }


@router.get("/learning/exercises/recommended")
def recommended_learning_exercises(
    db: DatabaseDep,
    project_id: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=25, ge=1, le=50),
    offset: int = Query(default=0, ge=0, le=500),
) -> dict[str, Any]:
    """Rank only exercises that match real tracked skills and saved evidence."""
    if project_id:
        _project(db, project_id)
        rows = db.fetch_all(
            "SELECT s.id,s.name,s.level,"
            "(SELECT a.score FROM learning_assessments a WHERE a.skill_id=s.id "
            "ORDER BY a.assessed_at DESC,a.id DESC LIMIT 1) AS latest_score "
            "FROM learning_skills s WHERE s.project_id=? OR s.project_id IS NULL ORDER BY s.name,s.id",
            (project_id,),
        )
    else:
        rows = db.fetch_all(
            "SELECT s.id,s.name,s.level,"
            "(SELECT a.score FROM learning_assessments a WHERE a.skill_id=s.id "
            "ORDER BY a.assessed_at DESC,a.id DESC LIMIT 1) AS latest_score "
            "FROM learning_skills s ORDER BY s.name,s.id"
        )
    skills = [dict(row) for row in rows]
    matches = recommend_learning_exercises(skills)
    return {
        "catalog_version": 1,
        "personalized": bool(skills),
        "basis": "saved_skill_names_levels_and_latest_assessment_scores",
        "project_id": project_id,
        "items": matches[offset : offset + limit],
        "total": len(matches),
        "limit": limit,
        "offset": offset,
    }


@router.post("/learning/plans/{plan_id}/exercises/{exercise_id}")
def add_curated_exercise_to_plan(
    plan_id: str,
    exercise_id: str,
    response: Response,
    db: DatabaseDep,
    events: EventsDep,
) -> dict[str, Any]:
    """Attach one authored exercise to a plan; retries return the same step."""
    exercise = get_learning_exercise(exercise_id)
    if exercise is None:
        raise NotFoundError("Learning exercise not found", code="LEARNING_EXERCISE_NOT_FOUND")
    with db.transaction() as conn:
        plan = conn.execute(
            "SELECT id,skill_id FROM learning_plans WHERE id=?", (plan_id,)
        ).fetchone()
        if plan is None:
            raise NotFoundError("Learning plan not found", code="LEARNING_PLAN_NOT_FOUND")
        if plan["skill_id"]:
            skill = conn.execute(
                "SELECT name FROM learning_skills WHERE id=?", (plan["skill_id"],)
            ).fetchone()
            if skill is None:
                raise NotFoundError("Skill not found", code="SKILL_NOT_FOUND")
            if not learning_exercise_matches_skill(exercise, str(skill["name"])):
                raise ConflictError(
                    "The exercise does not match this plan's tracked skill",
                    code="LEARNING_EXERCISE_SKILL_MISMATCH",
                )
        existing = conn.execute(
            "SELECT * FROM learning_steps WHERE plan_id=? AND exercise_id=?",
            (plan_id, exercise_id),
        ).fetchone()
        if existing is not None:
            response.status_code = status.HTTP_200_OK
            return {"step": dict(existing), "exercise": exercise.as_dict(), "created": False}

        ordinal = conn.execute(
            "SELECT COALESCE(MAX(ordinal),-1)+1 AS next FROM learning_steps WHERE plan_id=?",
            (plan_id,),
        ).fetchone()["next"]
        step_id, now = new_id("step"), utc_now_iso()
        description = "\n".join((
            exercise.objective,
            "",
            "Instructions:",
            *[f"{index}. {item}" for index, item in enumerate(exercise.instructions, 1)],
            "",
            "Acceptance criteria:",
            *[f"- {item}" for item in exercise.acceptance_criteria],
            "",
            f"Estimated effort: {exercise.estimated_minutes} minutes. Level: {exercise.level}/5.",
        ))
        conn.execute(
            "INSERT INTO learning_steps(id,plan_id,title,description,exercise_id,ordinal,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (step_id, plan_id, exercise.title, description, exercise_id, ordinal, now, now),
        )
        step = conn.execute("SELECT * FROM learning_steps WHERE id=?", (step_id,)).fetchone()
    response.status_code = status.HTTP_201_CREATED
    events.emit(
        channel="system",
        event_type="learning.exercise_added",
        payload={"plan_id": plan_id, "step_id": step_id, "exercise_id": exercise_id},
    )
    return {"step": dict(step), "exercise": exercise.as_dict(), "created": True}


@router.get("/learning/skills/{skill_id}/progress")
def learning_skill_progress(skill_id: str, db: DatabaseDep) -> dict[str, Any]:
    """Report assessment evidence and a non-mutating level suggestion."""
    skill = db.fetch_one(
        "SELECT id,project_id,name,level FROM learning_skills WHERE id=?", (skill_id,)
    )
    if skill is None:
        raise NotFoundError("Skill not found", code="SKILL_NOT_FOUND")
    totals = db.fetch_one(
        "SELECT COUNT(*) AS total,"
        "SUM(CASE WHEN t.status='COMPLETED' THEN 1 ELSE 0 END) AS completed_task_evidence "
        "FROM learning_assessments a LEFT JOIN tasks t ON t.id=a.task_id "
        "WHERE a.skill_id=?",
        (skill_id,),
    )
    latest = db.fetch_one(
        "SELECT id,score,assessed_at FROM learning_assessments WHERE skill_id=? "
        "ORDER BY rowid DESC LIMIT 1",
        (skill_id,),
    )
    reviews = db.fetch_one(
        "SELECT SUM(CASE WHEN status='SCHEDULED' THEN 1 ELSE 0 END) AS scheduled,"
        "SUM(CASE WHEN status='COMPLETED' THEN 1 ELSE 0 END) AS completed,"
        "SUM(CASE WHEN status='SKIPPED' THEN 1 ELSE 0 END) AS skipped,"
        "MIN(CASE WHEN status='SCHEDULED' THEN due_at END) AS next_due_at "
        "FROM learning_revisions WHERE skill_id=?",
        (skill_id,),
    )
    latest_score = int(latest["score"]) if latest else None
    return {
        "skill_id": skill_id,
        "project_id": skill["project_id"],
        "user_level": int(skill["level"]),
        "level_suggestion": {
            "value": suggested_skill_level(latest_score) if latest_score is not None else None,
            "assessment_id": str(latest["id"]) if latest else None,
            "score": latest_score,
            "assessed_at": str(latest["assessed_at"]) if latest else None,
            "method": "latest_assessment_score_band_0_to_5",
        },
        "assessments": {
            "total": int(totals["total"] or 0) if totals else 0,
            "with_completed_task_evidence": int(totals["completed_task_evidence"] or 0) if totals else 0,
        },
        "reviews": {
            "scheduled": int(reviews["scheduled"] or 0) if reviews else 0,
            "completed": int(reviews["completed"] or 0) if reviews else 0,
            "skipped": int(reviews["skipped"] or 0) if reviews else 0,
            "next_due_at": str(reviews["next_due_at"]) if reviews and reviews["next_due_at"] else None,
        },
    }


@router.post("/learning/skills", status_code=status.HTTP_201_CREATED)
def create_skill(payload: SkillCreate, db: DatabaseDep, events: EventsDep):
    if payload.project_id:
        _project(db, payload.project_id)
    skill_id, now = new_id("skill"), utc_now_iso()
    db.execute("INSERT INTO learning_skills(id,project_id,name,level,notes,created_at,updated_at) VALUES(?,?,?,?,?,?,?)", (skill_id, payload.project_id, payload.name.strip(), payload.level, payload.notes, now, now))
    events.emit(channel="system", event_type="learning.skill_created", payload={"skill_id": skill_id})
    return dict(db.fetch_one("SELECT * FROM learning_skills WHERE id=?", (skill_id,)))


@router.patch("/learning/skills/{skill_id}")
def update_skill(skill_id: str, payload: SkillCreate, db: DatabaseDep, events: EventsDep):
    if db.fetch_one("SELECT id FROM learning_skills WHERE id=?", (skill_id,)) is None:
        raise NotFoundError("Skill not found", code="SKILL_NOT_FOUND")
    db.execute("UPDATE learning_skills SET name=?,level=?,notes=?,updated_at=? WHERE id=?", (payload.name.strip(), payload.level, payload.notes, utc_now_iso(), skill_id))
    events.emit(channel="system", event_type="learning.skill_updated", payload={"skill_id": skill_id})
    return dict(db.fetch_one("SELECT * FROM learning_skills WHERE id=?", (skill_id,)))


@router.get("/learning/plans")
def list_learning_plans(db: DatabaseDep, project_id: str | None = None):
    if project_id:
        _project(db, project_id)
        rows = db.fetch_all("SELECT * FROM learning_plans WHERE project_id=? OR project_id IS NULL ORDER BY updated_at DESC", (project_id,))
    else:
        rows = db.fetch_all("SELECT * FROM learning_plans ORDER BY updated_at DESC")
    return [dict(row) for row in rows]


@router.post("/learning/plans", status_code=status.HTTP_201_CREATED)
def create_learning_plan(payload: LearningPlanCreate, auth: AuthDep, db: DatabaseDep, events: EventsDep):
    if payload.project_id:
        _project(db, payload.project_id)
    if payload.skill_id:
        skill = db.fetch_one(
            "SELECT id,project_id FROM learning_skills WHERE id=?", (payload.skill_id,)
        )
        if skill is None:
            raise NotFoundError("Skill not found", code="SKILL_NOT_FOUND")
        if skill["project_id"] is not None and skill["project_id"] != payload.project_id:
            raise ConflictError(
                "A project-scoped skill cannot be used in a different learning scope",
                code="LEARNING_SCOPE_MISMATCH",
            )
    plan_id, now = new_id("learn"), utc_now_iso()
    db.execute("INSERT INTO learning_plans(id,project_id,skill_id,title,objective,target_date,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)", (plan_id, payload.project_id, payload.skill_id, payload.title.strip(), payload.objective, payload.target_date.isoformat() if payload.target_date else None, auth.user.id, now, now))
    events.emit(channel="system", event_type="learning.plan_created", payload={"plan_id": plan_id})
    return get_learning_plan(plan_id, db)


@router.get("/learning/plans/{plan_id}")
def get_learning_plan(plan_id: str, db: DatabaseDep):
    row = db.fetch_one("SELECT * FROM learning_plans WHERE id=?", (plan_id,))
    if row is None:
        raise NotFoundError("Learning plan not found", code="LEARNING_PLAN_NOT_FOUND")
    result = dict(row)
    result["steps"] = [dict(step) for step in db.fetch_all("SELECT * FROM learning_steps WHERE plan_id=? ORDER BY ordinal,created_at", (plan_id,))]
    result["progress"] = _learning_plan_progress(plan_id, db)
    return result


@router.get("/learning/plans/{plan_id}/progress")
def get_learning_plan_progress(plan_id: str, db: DatabaseDep):
    return _learning_plan_progress(plan_id, db)


def _learning_plan_progress(plan_id: str, db: DatabaseDep) -> dict[str, Any]:
    if db.fetch_one("SELECT id FROM learning_plans WHERE id=?", (plan_id,)) is None:
        raise NotFoundError("Learning plan not found", code="LEARNING_PLAN_NOT_FOUND")

    step_rows = db.fetch_all(
        "SELECT status,COUNT(*) AS total FROM learning_steps WHERE plan_id=? GROUP BY status",
        (plan_id,),
    )
    steps = {"TODO": 0, "IN_PROGRESS": 0, "COMPLETED": 0, "SKIPPED": 0}
    for row in step_rows:
        steps[str(row["status"])] = int(row["total"])
    total_steps = sum(steps.values())
    latest_assessment = db.fetch_one(
        "SELECT score,assessed_at FROM learning_assessments WHERE plan_id=? "
        "ORDER BY rowid DESC LIMIT 1",
        (plan_id,),
    )
    assessment_counts = db.fetch_one(
        "SELECT COUNT(*) AS total,SUM(CASE WHEN task_id IS NOT NULL THEN 1 ELSE 0 END) AS evidenced "
        "FROM learning_assessments WHERE plan_id=?",
        (plan_id,),
    )
    review_rows = db.fetch_all(
        "SELECT status,COUNT(*) AS total FROM learning_revisions WHERE plan_id=? GROUP BY status",
        (plan_id,),
    )
    reviews = {"SCHEDULED": 0, "COMPLETED": 0, "SKIPPED": 0}
    for row in review_rows:
        reviews[str(row["status"])] = int(row["total"])
    next_review = db.fetch_one(
        "SELECT MIN(due_at) AS due_at FROM learning_revisions "
        "WHERE plan_id=? AND status='SCHEDULED'",
        (plan_id,),
    )
    return {
        "plan_id": plan_id,
        "steps": {
            **steps,
            "total": total_steps,
            "completion_percent": round(steps["COMPLETED"] * 100 / total_steps) if total_steps else 0,
        },
        "assessments": {
            "total": int(assessment_counts["total"]) if assessment_counts else 0,
            "with_completed_task_evidence": int(assessment_counts["evidenced"] or 0) if assessment_counts else 0,
            "latest_score": int(latest_assessment["score"]) if latest_assessment else None,
            "latest_assessed_at": str(latest_assessment["assessed_at"]) if latest_assessment else None,
        },
        "reviews": {
            **reviews,
            "next_due_at": next_review["due_at"] if next_review else None,
        },
    }


@router.patch("/learning/plans/{plan_id}")
def update_learning_plan(plan_id: str, payload: LearningPlanUpdate, db: DatabaseDep, events: EventsDep):
    if db.fetch_one("SELECT id FROM learning_plans WHERE id=?", (plan_id,)) is None:
        raise NotFoundError("Learning plan not found", code="LEARNING_PLAN_NOT_FOUND")
    data = payload.model_dump(exclude_unset=True)
    if data:
        if data.get("target_date") is not None:
            data["target_date"] = data["target_date"].isoformat()
        values = list(data.values()) + [utc_now_iso(), plan_id]
        db.execute(f"UPDATE learning_plans SET {','.join(f'{key}=?' for key in data)},updated_at=? WHERE id=?", tuple(values))
    events.emit(channel="system", event_type="learning.plan_updated", payload={"plan_id": plan_id})
    return get_learning_plan(plan_id, db)


@router.post("/learning/plans/{plan_id}/steps", status_code=status.HTTP_201_CREATED)
def create_step(plan_id: str, payload: StepCreate, db: DatabaseDep, events: EventsDep):
    plan = db.fetch_one("SELECT id FROM learning_plans WHERE id=?", (plan_id,))
    if plan is None:
        raise NotFoundError("Learning plan not found", code="LEARNING_PLAN_NOT_FOUND")
    ordinal = db.fetch_one("SELECT COALESCE(MAX(ordinal),-1)+1 AS next FROM learning_steps WHERE plan_id=?", (plan_id,))["next"]
    step_id, now = new_id("step"), utc_now_iso()
    db.execute("INSERT INTO learning_steps(id,plan_id,title,description,resource_url,due_at,ordinal,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)", (step_id, plan_id, payload.title.strip(), payload.description, payload.resource_url, payload.due_at.isoformat() if payload.due_at else None, ordinal, now, now))
    events.emit(channel="system", event_type="learning.step_created", payload={"step_id": step_id, "plan_id": plan_id})
    return dict(db.fetch_one("SELECT * FROM learning_steps WHERE id=?", (step_id,)))


@router.patch("/learning/steps/{step_id}")
def update_step(step_id: str, payload: StepUpdate, db: DatabaseDep, events: EventsDep):
    if db.fetch_one("SELECT id FROM learning_steps WHERE id=?", (step_id,)) is None:
        raise NotFoundError("Learning step not found", code="LEARNING_STEP_NOT_FOUND")
    data = payload.model_dump(exclude_unset=True)
    if data:
        if data.get("due_at") is not None:
            data["due_at"] = data["due_at"].isoformat()
        if data.get("status") == "COMPLETED":
            data["completed_at"] = utc_now_iso()
        elif data.get("status") and data["status"] != "COMPLETED":
            data["completed_at"] = None
        values = list(data.values()) + [utc_now_iso(), step_id]
        db.execute(f"UPDATE learning_steps SET {','.join(f'{key}=?' for key in data)},updated_at=? WHERE id=?", tuple(values))
    events.emit(channel="system", event_type="learning.step_updated", payload={"step_id": step_id})
    return dict(db.fetch_one("SELECT * FROM learning_steps WHERE id=?", (step_id,)))


@router.post("/learning/steps/{step_id}/task")
def create_task_from_learning_step(step_id: str, response: Response, task_engine: TaskEngineDep, events: EventsDep):
    task, created = task_engine.create_from_learning_step(step_id)
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    if created:
        events.emit(channel="system", event_type="learning.step_task_created", task_id=task.id, payload={"step_id": step_id, "project_id": task.project_id})
    read = TaskRead.model_validate(task)
    read.allowed_transitions = allowed_transitions(task.status)
    return {"task": read, "created": created}


@router.get("/learning/revisions")
def list_learning_revisions(
    db: DatabaseDep,
    project_id: str | None = None,
    revision_status: Literal["SCHEDULED", "COMPLETED", "SKIPPED"] | None = Query(default=None, alias="status"),
):
    clauses: list[str] = []
    params: list[Any] = []
    if project_id:
        _project(db, project_id)
        clauses.append("(s.project_id=? OR s.project_id IS NULL)")
        params.append(project_id)
    if revision_status:
        clauses.append("r.status=?")
        params.append(revision_status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = db.fetch_all(
        "SELECT r.*,s.name AS skill_name,s.project_id FROM learning_revisions r "
        "JOIN learning_skills s ON s.id=r.skill_id "
        f"{where} ORDER BY r.due_at ASC,r.created_at ASC",
        tuple(params),
    )
    return [dict(row) for row in rows]


@router.post("/learning/revisions", status_code=status.HTTP_201_CREATED)
def create_learning_revision(
    payload: LearningRevisionCreate,
    db: DatabaseDep,
    events: EventsDep,
    auth: AuthDep,
    reminders: ReminderServiceDep,
):
    skill = db.fetch_one("SELECT id,project_id FROM learning_skills WHERE id=?", (payload.skill_id,))
    if skill is None:
        raise NotFoundError("Skill not found", code="SKILL_NOT_FOUND")
    if payload.plan_id:
        plan = db.fetch_one("SELECT id,project_id,skill_id FROM learning_plans WHERE id=?", (payload.plan_id,))
        if plan is None:
            raise NotFoundError("Learning plan not found", code="LEARNING_PLAN_NOT_FOUND")
        if plan["skill_id"] is not None and plan["skill_id"] != payload.skill_id:
            raise ConflictError("Revision skill does not match the learning plan", code="LEARNING_SCOPE_MISMATCH")
        if skill["project_id"] is not None and skill["project_id"] != plan["project_id"]:
            raise ConflictError("Revision cannot cross project scope", code="LEARNING_SCOPE_MISMATCH")
    if payload.step_id:
        if not payload.plan_id:
            raise ConflictError("A learning step revision must include its plan", code="LEARNING_STEP_SCOPE_REQUIRED")
        if db.fetch_one("SELECT id FROM learning_steps WHERE id=? AND plan_id=?", (payload.step_id, payload.plan_id)) is None:
            raise NotFoundError("Learning step not found in this plan", code="LEARNING_STEP_NOT_FOUND")
    revision_id, now = new_id("rev"), utc_now_iso()
    reminder_id: str | None = None
    reminder_data: tuple[str, str, str | None, dict[str, object]] | None = None
    local_due = datetime.combine(payload.due_at, time(hour=9)).astimezone(timezone.utc)
    project_active = True
    if skill["project_id"]:
        project = db.fetch_one("SELECT status FROM projects WHERE id=?", (skill["project_id"],))
        project_active = bool(project and project["status"] == "ACTIVE")

    with db.transaction() as conn:
        if local_due > utc_now() and project_active:
            reminder_data = reminders.create_in_transaction(
                conn,
                title=payload.title,
                body="Scheduled learning review is due.",
                due_at=local_due,
                created_by=auth.user.id,
                project_id=str(skill["project_id"]) if skill["project_id"] else None,
            )
            reminder_id = reminder_data[0]
        conn.execute(
            "INSERT INTO learning_revisions(id,skill_id,plan_id,step_id,title,due_at,status,notes,completed_at,created_at,updated_at,reminder_id) "
            "VALUES(?,?,?,?,?,?,'SCHEDULED',?,NULL,?,?,?)",
            (revision_id, payload.skill_id, payload.plan_id, payload.step_id, payload.title.strip(), payload.due_at.isoformat(), payload.notes, now, now, reminder_id),
        )
        revision_event = events.append_in_transaction(
            conn,
            channel="system",
            event_type="learning.revision_scheduled",
            payload={"revision_id": revision_id, "skill_id": payload.skill_id, "plan_id": payload.plan_id, "reminder_id": reminder_id},
        )
    if reminder_data:
        reminders.publish_created(
            reminder_id=reminder_data[0],
            due_at=reminder_data[1],
            project_id=reminder_data[2],
            created_by=auth.user.id,
            task_id=None,
            event=reminder_data[3],
        )
    events.publish(revision_event)
    return dict(db.fetch_one("SELECT r.*,s.name AS skill_name,s.project_id FROM learning_revisions r JOIN learning_skills s ON s.id=r.skill_id WHERE r.id=?", (revision_id,)))


@router.patch("/learning/revisions/{revision_id}")
def update_learning_revision(
    revision_id: str,
    payload: LearningRevisionUpdate,
    db: DatabaseDep,
    events: EventsDep,
    auth: AuthDep,
    reminders: ReminderServiceDep,
):
    row = db.fetch_one("SELECT * FROM learning_revisions WHERE id=?", (revision_id,))
    if row is None:
        raise NotFoundError("Learning revision not found", code="LEARNING_REVISION_NOT_FOUND")
    if row["status"] != "SCHEDULED":
        raise ConflictError("This revision has already been closed", code="LEARNING_REVISION_CLOSED")
    now = utc_now_iso()
    reminder_event: dict[str, object] | None = None
    reminder_due: str | None = None
    with db.transaction() as conn:
        conn.execute(
            "UPDATE learning_revisions SET status=?,notes=?,completed_at=?,updated_at=? WHERE id=?",
            (payload.status, payload.notes if payload.notes is not None else row["notes"], now if payload.status == "COMPLETED" else None, now, revision_id),
        )
        if row["reminder_id"]:
            reminder_due, reminder_event = reminders.cancel_in_transaction(conn, reminder_id=str(row["reminder_id"]))
        revision_event = events.append_in_transaction(
            conn,
            channel="system",
            event_type="learning.revision_updated",
            payload={"revision_id": revision_id, "status": payload.status, "reminder_id": row["reminder_id"]},
        )
    if reminder_event and row["reminder_id"]:
        reminders.publish_cancelled(
            reminder_id=str(row["reminder_id"]),
            actor=auth.user.id,
            due_at=reminder_due,
            event=reminder_event,
        )
    events.publish(revision_event)
    return dict(db.fetch_one("SELECT r.*,s.name AS skill_name,s.project_id FROM learning_revisions r JOIN learning_skills s ON s.id=r.skill_id WHERE r.id=?", (revision_id,)))


@router.get("/learning/assessments")
def list_learning_assessments(db: DatabaseDep, skill_id: str | None = None, project_id: str | None = None):
    clauses: list[str] = []
    params: list[Any] = []
    if skill_id:
        if db.fetch_one("SELECT id FROM learning_skills WHERE id=?", (skill_id,)) is None:
            raise NotFoundError("Skill not found", code="SKILL_NOT_FOUND")
        clauses.append("a.skill_id=?")
        params.append(skill_id)
    if project_id:
        _project(db, project_id)
        clauses.append("(s.project_id=? OR s.project_id IS NULL)")
        params.append(project_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = db.fetch_all(
        "SELECT a.*,s.name AS skill_name,s.project_id,t.title AS task_title,"
        "r.id AS revision_id,r.due_at AS review_due_at,r.status AS review_status,"
        "CASE WHEN a.rowid=(SELECT MAX(a2.rowid) FROM learning_assessments a2 WHERE a2.skill_id=a.skill_id) "
        "THEN 1 ELSE 0 END AS is_latest "
        "FROM learning_assessments a JOIN learning_skills s ON s.id=a.skill_id "
        "LEFT JOIN tasks t ON t.id=a.task_id "
        "LEFT JOIN learning_revisions r ON r.assessment_id=a.id "
        f"{where} ORDER BY a.assessed_at DESC,a.rowid DESC",
        tuple(params),
    )
    return [{**dict(row), "is_latest": bool(row["is_latest"])} for row in rows]


@router.post("/learning/assessments", status_code=status.HTTP_201_CREATED)
def create_learning_assessment(payload: LearningAssessmentCreate, auth: AuthDep, db: DatabaseDep, events: EventsDep):
    skill = db.fetch_one("SELECT id,project_id FROM learning_skills WHERE id=?", (payload.skill_id,))
    if skill is None:
        raise NotFoundError("Skill not found", code="SKILL_NOT_FOUND")
    plan = None
    if payload.plan_id:
        plan = db.fetch_one("SELECT id,project_id,skill_id FROM learning_plans WHERE id=?", (payload.plan_id,))
        if plan is None:
            raise NotFoundError("Learning plan not found", code="LEARNING_PLAN_NOT_FOUND")
        if plan["skill_id"] not in (None, payload.skill_id):
            raise ConflictError("Assessment skill does not match the learning plan", code="LEARNING_SCOPE_MISMATCH")
        if skill["project_id"] is not None and skill["project_id"] != plan["project_id"]:
            raise ConflictError("Assessment cannot cross project scope", code="LEARNING_SCOPE_MISMATCH")
    task_title = None
    if payload.task_id:
        task = db.fetch_one("SELECT id,project_id,title,status FROM tasks WHERE id=?", (payload.task_id,))
        if task is None:
            raise NotFoundError("Evidence task not found", code="TASK_NOT_FOUND")
        expected_project = plan["project_id"] if plan else skill["project_id"]
        if expected_project is not None and task["project_id"] != expected_project:
            raise ConflictError("Evidence task belongs to a different project", code="LEARNING_SCOPE_MISMATCH")
        if task["status"] != "COMPLETED":
            raise ConflictError("Only completed tasks can be recorded as learning evidence", code="LEARNING_TASK_NOT_COMPLETED")
        task_title = task["title"]
    assessment_id, now = new_id("assess"), utc_now_iso()
    db.execute(
        "INSERT INTO learning_assessments(id,skill_id,plan_id,task_id,score,summary,assessed_at,created_by) VALUES(?,?,?,?,?,?,?,?)",
        (assessment_id, payload.skill_id, payload.plan_id, payload.task_id, payload.score, payload.summary.strip(), now, auth.user.id),
    )
    db.execute("UPDATE learning_skills SET updated_at=? WHERE id=?", (now, payload.skill_id))
    events.emit(channel="system", event_type="learning.assessed", payload={"assessment_id": assessment_id, "skill_id": payload.skill_id, "task_id": payload.task_id})
    row = dict(db.fetch_one("SELECT * FROM learning_assessments WHERE id=?", (assessment_id,)))
    row.update(
        skill_name=db.fetch_one("SELECT name FROM learning_skills WHERE id=?", (payload.skill_id,))["name"],
        project_id=skill["project_id"],
        task_title=task_title,
        revision_id=None,
        review_due_at=None,
        review_status=None,
        is_latest=True,
    )
    return row


@router.post("/learning/assessments/{assessment_id}/schedule-review")
def schedule_learning_review(
    assessment_id: str,
    response: Response,
    db: DatabaseDep,
    events: EventsDep,
    auth: AuthDep,
    reminders: ReminderServiceDep,
):
    """Schedule the next spaced review from the latest assessment for a skill.

    Repeating a request for an assessment returns its original review. A review
    already open for the skill must be closed before advancing the schedule.
    """
    result = LearningReviewService(db, events, reminders).schedule_from_assessment(
        assessment_id, actor=auth.user.id
    )
    response.status_code = status.HTTP_201_CREATED if result["created"] else status.HTTP_200_OK
    return result
