"""Dependency-aware, approval-gated workflows over OpenCode's configured agents.

Workflows are user-authored DAGs dispatched one eligible step at a time; every
step gets its own exact-parameter approval. All steps share one OpenCode session
so later agents inherit the earlier conversation context. Failures pause the
workflow and require an explicit retry action.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from app.api.dependencies import (
    ApprovalServiceDep,
    AuditDep,
    AuthDep,
    DatabaseDep,
    EventsDep,
    ExecutionEngineDep,
    WorkspaceRootsDep,
    get_opencode_adapter,
    require_auth,
)
from app.api.routes.opencode import resolve_task_model
from app.api.routes.executions import (
    _auto_context_ids,
    _prompt_with_documents,
    _prompt_with_memory,
)
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.utils import new_id, utc_now_iso
from app.models.entities import AuditEntry
from app.opencode.adapter import OpenCodeRequestError, OpenCodeUnavailableError
from app.security.paths import resolve_within
from app.security.permissions import operation_fingerprint, requires_approval
from app.services.approvals import ApprovalExpiredError, ApprovalNotUsableError
from app.services.execution import Execution, ExecutionFailedError, SubmitRequest

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/agent/workflows", tags=["agent workflows"], dependencies=[Depends(require_auth)])
OPERATION = "opencode.prompt.submit"
ACTIVE_EXECUTIONS = ("PENDING", "DISPATCHED", "RUNNING")
TERMINAL_EXECUTIONS = {"COMPLETED", "FAILED", "CANCELLED", "INTERRUPTED"}


class AgentWorkflowStepInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1, max_length=32_000)
    agent: str = Field(min_length=1, max_length=80)
    model_task_type: str | None = Field(
        default=None, min_length=2, max_length=32, pattern=r"^[a-z][a-z0-9_-]*$"
    )
    memory_ids: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(
        default_factory=list, max_length=20
    )
    document_ids: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(
        default_factory=list, max_length=20
    )
    auto_context: bool = False
    # None preserves the original ordered-chain behavior for older clients.
    # An explicit [] marks an independent step.
    depends_on: list[StrictInt] | None = Field(default=None, max_length=9)

    @field_validator("depends_on")
    @classmethod
    def unique_dependencies(cls, value: list[int] | None) -> list[int] | None:
        if value is not None and len(set(value)) != len(value):
            raise ValueError("depends_on must not contain duplicate step ordinals")
        return value


class AgentWorkflowCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=80)
    workspace_path: str = Field(min_length=1, max_length=500)
    title: str = Field(min_length=1, max_length=200)
    steps: list[AgentWorkflowStepInput] = Field(min_length=1, max_length=10)


class AgentWorkflowDispatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approval_id: str | None = Field(default=None, max_length=120)


def _workflow_or_404(db: DatabaseDep, workflow_id: str):
    row = db.fetch_one("SELECT * FROM agent_workflows WHERE id=?", (workflow_id,))
    if row is None:
        raise NotFoundError("Agent workflow not found", code="AGENT_WORKFLOW_NOT_FOUND")
    return row


def _workflow_read(db: DatabaseDep, workflow_id: str) -> dict[str, Any]:
    workflow = dict(_workflow_or_404(db, workflow_id))
    step_rows = db.fetch_all(
        "SELECT s.*,e.status AS execution_status,e.opencode_session_id,a.status AS approval_status "
        "FROM agent_workflow_steps s LEFT JOIN executions e ON e.id=s.execution_id "
        "LEFT JOIN approvals a ON a.id=s.approval_id "
        "WHERE s.workflow_id=? ORDER BY s.ordinal",
        (workflow_id,),
    )
    steps: list[dict[str, Any]] = []
    for raw in step_rows:
        step = dict(raw)
        step["depends_on"] = json.loads(str(step["depends_on"]))
        step["memory_ids"] = json.loads(str(step.get("memory_ids") or "[]"))
        step["document_ids"] = json.loads(str(step.get("document_ids") or "[]"))
        step["auto_context"] = bool(step.get("auto_context", 0))
        step["attempts"] = [
            dict(attempt)
            for attempt in db.fetch_all(
                "SELECT a.ordinal,a.status,a.approval_id,a.execution_id,a.created_at,a.updated_at,"
                "e.status AS execution_status,e.exit_reason,e.started_at,e.finished_at "
                "FROM agent_workflow_attempts a LEFT JOIN executions e ON e.id=a.execution_id "
                "WHERE a.step_id=? ORDER BY a.ordinal",
                (step["id"],),
            )
        ]
        steps.append(step)
    workflow["steps"] = steps
    return workflow


def _workflow_dependencies(payload: AgentWorkflowCreate) -> list[list[int]]:
    """Normalize legacy chains and reject invalid or cyclic dependency graphs."""
    dependencies = [
        step.depends_on if step.depends_on is not None else ([index - 1] if index else [])
        for index, step in enumerate(payload.steps)
    ]
    count = len(dependencies)
    for ordinal, prerequisites in enumerate(dependencies):
        if any(item < 0 or item >= count or item == ordinal for item in prerequisites):
            raise AppError(
                "Each prerequisite must reference a different step in this workflow.",
                status_code=422,
                code="AGENT_WORKFLOW_DEPENDENCY_INVALID",
            )

    marks = [0] * count

    def visit(ordinal: int) -> None:
        if marks[ordinal] == 1:
            raise AppError(
                "Workflow step dependencies cannot contain a cycle.",
                status_code=422,
                code="AGENT_WORKFLOW_DEPENDENCY_CYCLE",
            )
        if marks[ordinal] == 2:
            return
        marks[ordinal] = 1
        for prerequisite in dependencies[ordinal]:
            visit(prerequisite)
        marks[ordinal] = 2

    for ordinal in range(count):
        visit(ordinal)
    return dependencies


def _next_ready_step(db: DatabaseDep, workflow_id: str):
    """Return the active step or the first pending step whose prerequisites are complete."""
    rows = db.fetch_all(
        "SELECT * FROM agent_workflow_steps WHERE workflow_id=? ORDER BY ordinal",
        (workflow_id,),
    )
    for row in rows:
        if row["status"] in ("RUNNING", "WAITING_FOR_APPROVAL", "FAILED"):
            return row
    completed = {int(row["ordinal"]) for row in rows if row["status"] == "COMPLETED"}
    for row in rows:
        if row["status"] != "PENDING":
            continue
        prerequisites = json.loads(str(row["depends_on"]))
        if all(int(item) in completed for item in prerequisites):
            return row
    return None


def _approval_parameters(
    workflow,
    step,
    model_selection: dict[str, str] | None = None,
    *,
    prompt: str | None = None,
    memory_ids: list[str] | None = None,
    document_ids: list[str] | None = None,
) -> dict[str, Any]:
    resolved_prompt = str(step["prompt"]) if prompt is None else prompt
    resolved_memory_ids = memory_ids if memory_ids is not None else json.loads(str(step["memory_ids"] or "[]"))
    resolved_document_ids = document_ids if document_ids is not None else json.loads(str(step["document_ids"] or "[]"))
    parameters = {
        "project_id": workflow["project_id"],
        "workspace_path": workflow["workspace_path"],
        "prompt_sha256": hashlib.sha256(resolved_prompt.encode("utf-8")).hexdigest(),
        "session_id": workflow["session_id"],
        "agent": step["agent"],
    }
    if resolved_memory_ids:
        parameters["memory_ids"] = resolved_memory_ids
    if resolved_document_ids:
        parameters["document_ids"] = resolved_document_ids
    if bool(step["auto_context"]):
        parameters["context_mode"] = "auto_relevant"
    if step["model_task_type"]:
        parameters.update({
            "model_task_type": step["model_task_type"],
            "model_provider": model_selection["provider_id"] if model_selection else None,
            "model_id": model_selection["model_id"] if model_selection else None,
        })
    return parameters


def _emit(events: EventsDep, event_type: str, workflow_id: str, step_id: str | None = None, **extra: Any) -> None:
    events.emit(
        channel="system",
        event_type=event_type,
        payload={"workflow_id": workflow_id, "step_id": step_id, **extra},
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def create_workflow(
    payload: AgentWorkflowCreate,
    auth: AuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
    roots: WorkspaceRootsDep,
) -> dict[str, Any]:
    dependencies = _workflow_dependencies(payload)
    project = db.fetch_one("SELECT id,status FROM projects WHERE id=?", (payload.project_id,))
    if project is None:
        raise NotFoundError("Project not found", code="PROJECT_NOT_FOUND")
    if project["status"] != "ACTIVE":
        raise ConflictError("Cannot create an agent workflow for an archived project", code="PROJECT_ARCHIVED")
    workspace = str(resolve_within(payload.workspace_path, roots))
    # Validate every explicit reference before persisting the workflow. Auto
    # retrieval remains opt-in and is repeated at dispatch so its exact content
    # can be bound to that step's approval.
    for step in payload.steps:
        memory_ids = list(step.memory_ids)
        document_ids = list(step.document_ids)
        if step.auto_context:
            matched_memory, matched_documents = _auto_context_ids(
                db, project_id=payload.project_id, prompt=step.prompt
            )
            memory_ids = list(dict.fromkeys([*memory_ids, *matched_memory]))
            document_ids = list(dict.fromkeys([*document_ids, *matched_documents]))
        contextual_prompt = _prompt_with_memory(
            db, project_id=payload.project_id, prompt=step.prompt, memory_ids=memory_ids
        )
        _prompt_with_documents(
            db, project_id=payload.project_id, prompt=contextual_prompt, document_ids=document_ids
        )
    workflow_id, now = new_id("awf"), utc_now_iso()
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO agent_workflows(id,project_id,title,workspace_path,status,session_id,created_by,created_at,updated_at) "
            "VALUES(?,?,?,?,'READY',NULL,?,?,?)",
            (workflow_id, payload.project_id, payload.title.strip(), workspace, auth.user.id, now, now),
        )
        for ordinal, step in enumerate(payload.steps):
            conn.execute(
                "INSERT INTO agent_workflow_steps(id,workflow_id,ordinal,title,prompt,agent,model_task_type,memory_ids,document_ids,auto_context,depends_on,status,attempt,approval_id,execution_id,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,'PENDING',0,NULL,NULL,?,?)",
                (new_id("aws"), workflow_id, ordinal, step.title.strip(), step.prompt, step.agent, step.model_task_type, json.dumps(step.memory_ids), json.dumps(step.document_ids), int(step.auto_context), json.dumps(dependencies[ordinal]), now, now),
            )
    audit.record(AuditEntry(actor=auth.user.id, action="agent.workflow.create", entity_type="agent_workflow", entity_id=workflow_id, detail={"project_id": payload.project_id, "step_count": len(payload.steps)}))
    _emit(events, "agent.workflow.created", workflow_id, step_count=len(payload.steps))
    return _workflow_read(db, workflow_id)


@router.get("")
def list_workflows(
    auth: AuthDep,
    db: DatabaseDep,
    project_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    where = "WHERE project_id=?" if project_id else ""
    params: tuple[Any, ...] = (project_id,) if project_id else ()
    total_row = db.fetch_one(f"SELECT COUNT(*) AS n FROM agent_workflows {where}", params)
    rows = db.fetch_all(
        f"SELECT id,project_id,title,workspace_path,status,session_id,created_by,created_at,updated_at "
        f"FROM agent_workflows {where} ORDER BY updated_at DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    )
    return {"items": [_workflow_read(db, str(row["id"])) for row in rows], "total": int(total_row["n"] if total_row else 0), "limit": limit, "offset": offset}


@router.get("/{workflow_id}")
def get_workflow(workflow_id: str, auth: AuthDep, db: DatabaseDep) -> dict[str, Any]:
    return _workflow_read(db, workflow_id)


def _set_approval_closed(db: DatabaseDep, events: EventsDep, workflow_id: str, step, approval_status: str) -> None:
    mapping = {"REJECTED": "REJECTED", "CANCELLED": "REJECTED", "EXPIRED": "EXPIRED"}
    attempt_status = mapping.get(approval_status, "REJECTED")
    now = utc_now_iso()
    db.execute("UPDATE agent_workflow_attempts SET status=?,updated_at=? WHERE step_id=? AND ordinal=?", (attempt_status, now, step["id"], step["attempt"]))
    db.execute("UPDATE agent_workflow_steps SET status='FAILED',updated_at=? WHERE id=?", (now, step["id"]))
    db.execute("UPDATE agent_workflows SET status='PAUSED',updated_at=? WHERE id=?", (now, workflow_id))
    _emit(events, "agent.workflow.paused", workflow_id, step["id"], reason=f"approval_{approval_status.lower()}")


def reconcile_stranded_workflows(db, audit, events) -> list[str]:
    """Pause workflows whose backend stopped after claiming but before reservation."""
    rows = db.fetch_all(
        "SELECT s.id,s.workflow_id,s.attempt FROM agent_workflow_steps s "
        "JOIN agent_workflows w ON w.id=s.workflow_id "
        "WHERE s.status='RUNNING' AND s.execution_id IS NULL AND w.status='RUNNING'"
    )
    recovered: list[str] = []
    for row in rows:
        now = utc_now_iso()
        with db.transaction() as conn:
            changed = conn.execute(
                "UPDATE agent_workflow_steps SET status='FAILED',updated_at=? "
                "WHERE id=? AND status='RUNNING' AND execution_id IS NULL",
                (now, row["id"]),
            ).rowcount
            if changed != 1:
                continue
            conn.execute(
                "UPDATE agent_workflow_attempts SET status='FAILED',updated_at=? "
                "WHERE step_id=? AND ordinal=? AND status='RUNNING'",
                (now, row["id"], row["attempt"]),
            )
            conn.execute(
                "UPDATE agent_workflows SET status='PAUSED',updated_at=? WHERE id=?",
                (now, row["workflow_id"]),
            )
        audit.record(AuditEntry(actor="system", action="agent.workflow.reconcile", entity_type="agent_workflow", entity_id=row["workflow_id"], outcome="FAILURE", detail={"step_id": row["id"], "attempt": row["attempt"], "reason": "backend_restarted_before_execution_reservation"}, source="startup"))
        _emit(events, "agent.workflow.paused", str(row["workflow_id"]), str(row["id"]), reason="backend_restarted_before_execution_reservation")
        recovered.append(str(row["workflow_id"]))
    return recovered


def _sync_step_execution(db: DatabaseDep, events: EventsDep, workflow, step) -> bool:
    """Record a terminal central-execution result; never retry it here."""
    execution_status = step["execution_status"]
    if execution_status in (None, "PENDING", "DISPATCHED", "RUNNING"):
        return False
    now = utc_now_iso()
    if execution_status == "COMPLETED":
        step_status, workflow_status, attempt_status = "COMPLETED", "READY", "COMPLETED"
        remaining = db.fetch_one(
            "SELECT COUNT(*) AS n FROM agent_workflow_steps WHERE workflow_id=? AND id!=? AND status!='COMPLETED'",
            (workflow["id"], step["id"]),
        )
        if not remaining or int(remaining["n"]) == 0:
            workflow_status = "COMPLETED"
        event_type = "agent.workflow.step_completed"
    else:
        step_status, workflow_status = "FAILED", "PAUSED"
        attempt_status = execution_status if execution_status in ("CANCELLED", "INTERRUPTED") else "FAILED"
        event_type = "agent.workflow.paused"
    with db.transaction() as conn:
        conn.execute("UPDATE agent_workflow_steps SET status=?,updated_at=? WHERE id=?", (step_status, now, step["id"]))
        conn.execute("UPDATE agent_workflow_attempts SET status=?,updated_at=? WHERE step_id=? AND ordinal=?", (attempt_status, now, step["id"], step["attempt"]))
        conn.execute("UPDATE agent_workflows SET status=?,updated_at=? WHERE id=?", (workflow_status, now, workflow["id"]))
    _emit(events, event_type, workflow["id"], step["id"], execution_id=step["execution_id"], status=execution_status)
    return True


@router.post("/{workflow_id}/dispatch")
def dispatch_next_step(
    workflow_id: str,
    payload: AgentWorkflowDispatch,
    auth: AuthDep,
    db: DatabaseDep,
    approvals: ApprovalServiceDep,
    engine: ExecutionEngineDep,
    audit: AuditDep,
    events: EventsDep,
    adapter=Depends(get_opencode_adapter),
) -> dict[str, Any]:
    workflow = _workflow_or_404(db, workflow_id)
    if workflow["status"] == "PAUSED":
        raise ConflictError("This workflow is paused after a failed step; retry it explicitly first", code="AGENT_WORKFLOW_PAUSED")
    if workflow["status"] == "COMPLETED":
        return _workflow_read(db, workflow_id)
    if adapter is None:
        raise AppError("OpenCode is not running, so this workflow step was not dispatched.", status_code=503, code="OPENCODE_UNAVAILABLE")

    try:
        step = _next_ready_step(db, workflow_id)
        if step is None:
            remaining = db.fetch_one("SELECT COUNT(*) AS n FROM agent_workflow_steps WHERE workflow_id=? AND status!='COMPLETED'", (workflow_id,))
            if remaining and int(remaining["n"]) > 0:
                raise ConflictError("No workflow step is ready because its dependencies are unresolved", code="AGENT_WORKFLOW_DEPENDENCIES_BLOCKED")
            now = utc_now_iso()
            db.execute("UPDATE agent_workflows SET status='COMPLETED',updated_at=? WHERE id=?", (now, workflow_id))
            return _workflow_read(db, workflow_id)

        if step["status"] == "FAILED":
            db.execute("UPDATE agent_workflows SET status='PAUSED',updated_at=? WHERE id=?", (utc_now_iso(), workflow_id))
            raise ConflictError("This workflow is paused after a failed step; retry it explicitly first", code="AGENT_WORKFLOW_PAUSED")

        if step["status"] == "RUNNING":
            if not step["execution_id"]:
                # A parallel dispatcher owns the claim and is still reserving
                # the central execution. Startup reconciliation handles a
                # claim abandoned by a stopped process.
                return _workflow_read(db, workflow_id)
            current = dict(step)
            current.update(dict(db.fetch_one("SELECT status AS execution_status,opencode_session_id FROM executions WHERE id=?", (step["execution_id"],)) or {}))
            if not _sync_step_execution(db, events, workflow, current):
                return _workflow_read(db, workflow_id)
            workflow = _workflow_or_404(db, workflow_id)
            if workflow["status"] == "PAUSED" or workflow["status"] == "COMPLETED":
                return _workflow_read(db, workflow_id)
            step = _next_ready_step(db, workflow_id)
            if step is None:
                remaining = db.fetch_one("SELECT COUNT(*) AS n FROM agent_workflow_steps WHERE workflow_id=? AND status!='COMPLETED'", (workflow_id,))
                if remaining and int(remaining["n"]) > 0:
                    raise ConflictError("No workflow step is ready because its dependencies are unresolved", code="AGENT_WORKFLOW_DEPENDENCIES_BLOCKED")
                return _workflow_read(db, workflow_id)

        idempotency_key = f"agent-workflow:{workflow_id}:{step['id']}:{step['attempt']}"

        # Recover an execution that reached the shared engine before a process
        # stopped, without consuming its approval twice or submitting it again.
        existing = engine.find_by_idempotency(idempotency_key)
        if existing is not None:
            now = utc_now_iso()
            terminal = existing.status in TERMINAL_EXECUTIONS
            step_status = "COMPLETED" if existing.status == "COMPLETED" else "FAILED" if terminal else "RUNNING"
            attempt_status = existing.status if existing.status in ("CANCELLED", "INTERRUPTED") else step_status
            with db.transaction() as conn:
                conn.execute("UPDATE agent_workflow_steps SET status=?,execution_id=?,updated_at=? WHERE id=?", (step_status, existing.id, now, step["id"]))
                conn.execute("UPDATE agent_workflow_attempts SET status=?,execution_id=?,updated_at=? WHERE step_id=? AND ordinal=?", (attempt_status, existing.id, now, step["id"], step["attempt"]))
                conn.execute("UPDATE agent_workflows SET session_id=COALESCE(session_id,?),status=?,updated_at=? WHERE id=?", (existing.opencode_session_id, "PAUSED" if step_status == "FAILED" else "RUNNING" if step_status == "RUNNING" else "READY", now, workflow_id))
            if terminal:
                workflow = _workflow_or_404(db, workflow_id)
                _sync_step_execution(db, events, workflow, {**dict(step), "execution_status": existing.status})
            return _workflow_read(db, workflow_id)

        memory_ids = json.loads(str(step["memory_ids"] or "[]"))
        document_ids = json.loads(str(step["document_ids"] or "[]"))
        if bool(step["auto_context"]):
            matched_memory, matched_documents = _auto_context_ids(
                db, project_id=str(workflow["project_id"]), prompt=str(step["prompt"])
            )
            memory_ids = list(dict.fromkeys([*memory_ids, *matched_memory]))
            document_ids = list(dict.fromkeys([*document_ids, *matched_documents]))
        contextual_prompt = _prompt_with_memory(
            db, project_id=str(workflow["project_id"]), prompt=str(step["prompt"]), memory_ids=memory_ids
        )
        contextual_prompt = _prompt_with_documents(
            db, project_id=str(workflow["project_id"]), prompt=contextual_prompt, document_ids=document_ids
        )

        model_selection: dict[str, str] | None = None
        if step["model_task_type"]:
            try:
                model_selection = resolve_task_model(db, adapter, str(step["model_task_type"]))
            except (OpenCodeRequestError, OpenCodeUnavailableError) as exc:
                raise AppError("OpenCode model catalogue is unavailable", status_code=503, code="MODEL_CATALOG_UNAVAILABLE") from exc
        parameters = _approval_parameters(
            workflow, step, model_selection, prompt=contextual_prompt,
            memory_ids=memory_ids, document_ids=document_ids,
        )
        fingerprint = operation_fingerprint(OPERATION, parameters)

        if step["status"] == "WAITING_FOR_APPROVAL":
            approval = db.fetch_one("SELECT * FROM approvals WHERE id=?", (step["approval_id"],)) if step["approval_id"] else None
            if approval is None:
                _set_approval_closed(db, events, workflow_id, step, "CANCELLED")
                return _workflow_read(db, workflow_id)
            if approval["status"] in ("REJECTED", "CANCELLED", "EXPIRED"):
                _set_approval_closed(db, events, workflow_id, step, approval["status"])
                return _workflow_read(db, workflow_id)
            if approval["consumed_at"]:
                # Approval was burned before an execution row was reserved.
                _set_approval_closed(db, events, workflow_id, step, "EXPIRED")
                return _workflow_read(db, workflow_id)
            if approval["status"] != "APPROVED" or payload.approval_id is None:
                return _workflow_read(db, workflow_id)
            if payload.approval_id != step["approval_id"]:
                raise AppError("The supplied approval does not belong to the current workflow step.", status_code=409, code="AGENT_WORKFLOW_APPROVAL_MISMATCH")
        else:
            if payload.approval_id:
                raise AppError("No approval is waiting for this workflow step.", status_code=409, code="AGENT_WORKFLOW_APPROVAL_MISMATCH")

        agents = adapter.list_agents(directory=workflow["workspace_path"])
        allowed = any(
            item.get("id") == step["agent"]
            and item.get("mode") in ("primary", "all")
            and item.get("hidden") is not True
            and item.get("disabled") is not True
            for item in agents if isinstance(item, dict)
        )
        if not allowed:
            raise AppError("The assigned agent is no longer selectable in this OpenCode workspace.", status_code=422, code="AGENT_NOT_AVAILABLE")

        if workflow["session_id"] and workflow["session_id"] in adapter.active_sessions():
            return _workflow_read(db, workflow_id)
        # Keep a waiting workflow and its approval intact while saturated. The
        # engine repeats the guard in the reservation transaction for races.
        engine.ensure_capacity()

        if step["status"] != "WAITING_FOR_APPROVAL":
            if requires_approval(OPERATION):
                pending = approvals.create(
                    operation=OPERATION,
                    parameters=parameters,
                    reason=f"Agent workflow {workflow['title']} step {int(step['ordinal']) + 1}: {step['title']}",
                    project_id=workflow["project_id"],
                    user_id=auth.user.id,
                )
                attempt_number = int(step["attempt"]) + 1
                now = utc_now_iso()
                with db.transaction() as conn:
                    conn.execute(
                        "INSERT OR IGNORE INTO agent_workflow_attempts(id,step_id,ordinal,status,approval_id,execution_id,created_at,updated_at) "
                        "VALUES(?,?,?,'WAITING_FOR_APPROVAL',?,NULL,?,?)",
                        (new_id("awa"), step["id"], attempt_number, pending.id, now, now),
                    )
                    conn.execute("UPDATE agent_workflow_steps SET status='WAITING_FOR_APPROVAL',attempt=?,approval_id=?,execution_id=NULL,updated_at=? WHERE id=?", (attempt_number, pending.id, now, step["id"]))
                    conn.execute("UPDATE agent_workflows SET status='WAITING_FOR_APPROVAL',updated_at=? WHERE id=?", (now, workflow_id))
                _emit(events, "agent.workflow.approval_requested", workflow_id, step["id"], approval_id=pending.id, attempt=attempt_number)
                return _workflow_read(db, workflow_id)

        # Claim atomically before consuming the one-use approval or calling
        # OpenCode. A simultaneous dispatcher sees RUNNING and cannot submit
        # the same step a second time.
        claimed = False
        now = utc_now_iso()
        with db.transaction() as conn:
            changed = conn.execute(
                "UPDATE agent_workflow_steps SET status='RUNNING',updated_at=? WHERE id=? AND status=? AND attempt=?",
                (now, step["id"], step["status"], step["attempt"]),
            ).rowcount
            if changed == 1:
                conn.execute(
                    "UPDATE agent_workflow_attempts SET status='RUNNING',updated_at=? "
                    "WHERE step_id=? AND ordinal=? AND status='WAITING_FOR_APPROVAL'",
                    (now, step["id"], step["attempt"]),
                )
                conn.execute("UPDATE agent_workflows SET status='RUNNING',updated_at=? WHERE id=?", (now, workflow_id))
                claimed = True
        if not claimed:
            return _workflow_read(db, workflow_id)

        try:
            if step["status"] == "WAITING_FOR_APPROVAL":
                approvals.consume(str(step["approval_id"]), fingerprint)
            execution = engine.submit(
                SubmitRequest(
                    project_id=workflow["project_id"],
                    workspace_path=workflow["workspace_path"],
                    prompt=contextual_prompt,
                    idempotency_key=idempotency_key,
                    title=step["title"],
                    session_id=workflow["session_id"],
                    agent=step["agent"],
                    model_task_type=step["model_task_type"],
                    model_id=model_selection["model_id"] if model_selection else None,
                    model_provider=model_selection["provider_id"] if model_selection else None,
                ),
                adapter,
                actor=auth.user.id,
            )
        except (OpenCodeUnavailableError, OpenCodeRequestError) as exc:
            if claimed:
                _pause_claimed_step(db, events, workflow_id, step, engine.find_by_idempotency(idempotency_key))
            raise AppError("OpenCode could not dispatch this workflow step.", status_code=503, code="OPENCODE_UNAVAILABLE") from exc
        except AppError:
            if claimed:
                _pause_claimed_step(db, events, workflow_id, step, engine.find_by_idempotency(idempotency_key))
            raise

        now = utc_now_iso()
        with db.transaction() as conn:
            conn.execute("UPDATE agent_workflow_steps SET status='RUNNING',execution_id=?,updated_at=? WHERE id=?", (execution.id, now, step["id"]))
            conn.execute("UPDATE agent_workflow_attempts SET status='RUNNING',execution_id=?,updated_at=? WHERE step_id=? AND ordinal=?", (execution.id, now, step["id"], step["attempt"]))
            conn.execute("UPDATE agent_workflows SET status='RUNNING',session_id=COALESCE(session_id,?),updated_at=? WHERE id=?", (execution.opencode_session_id, now, workflow_id))
        audit.record(AuditEntry(actor=auth.user.id, action="agent.workflow.step.dispatch", entity_type="agent_workflow", entity_id=workflow_id, detail={"step_id": step["id"], "execution_id": execution.id, "agent": step["agent"], "attempt": step["attempt"]}))
        _emit(events, "agent.workflow.step_dispatched", workflow_id, step["id"], execution_id=execution.id, agent=step["agent"])
        return _workflow_read(db, workflow_id)
    except (OpenCodeRequestError, OpenCodeUnavailableError) as exc:
        raise AppError("OpenCode agent information is unavailable.", status_code=503, code="AGENT_CATALOG_UNAVAILABLE") from exc
    finally:
        close = getattr(adapter, "close", None)
        if callable(close):
            close()


@router.post("/{workflow_id}/retry")
def retry_paused_step(workflow_id: str, auth: AuthDep, db: DatabaseDep, audit: AuditDep, events: EventsDep) -> dict[str, Any]:
    workflow = _workflow_or_404(db, workflow_id)
    if workflow["status"] != "PAUSED":
        raise ConflictError("Only a paused workflow can be retried", code="AGENT_WORKFLOW_NOT_PAUSED")
    step = db.fetch_one("SELECT * FROM agent_workflow_steps WHERE workflow_id=? AND status='FAILED' ORDER BY ordinal LIMIT 1", (workflow_id,))
    if step is None:
        raise ConflictError("There is no failed workflow step to retry", code="AGENT_WORKFLOW_NO_FAILED_STEP")
    now = utc_now_iso()
    db.execute("UPDATE agent_workflow_steps SET status='PENDING',approval_id=NULL,execution_id=NULL,updated_at=? WHERE id=?", (now, step["id"]))
    db.execute("UPDATE agent_workflows SET status='READY',updated_at=? WHERE id=?", (now, workflow_id))
    audit.record(AuditEntry(actor=auth.user.id, action="agent.workflow.retry", entity_type="agent_workflow", entity_id=workflow_id, detail={"step_id": step["id"], "previous_attempt": step["attempt"]}))
    _emit(events, "agent.workflow.retry_requested", workflow_id, step["id"])
    return _workflow_read(db, workflow_id)


def _pause_claimed_step(db: DatabaseDep, events: EventsDep, workflow_id: str, step, execution) -> None:
    now = utc_now_iso()
    execution_id = execution.id if execution is not None else None
    with db.transaction() as conn:
        conn.execute("UPDATE agent_workflow_steps SET status='FAILED',execution_id=COALESCE(?,execution_id),updated_at=? WHERE id=?", (execution_id, now, step["id"]))
        conn.execute("UPDATE agent_workflow_attempts SET status='FAILED',execution_id=COALESCE(?,execution_id),updated_at=? WHERE step_id=? AND ordinal=?", (execution_id, now, step["id"], step["attempt"]))
        conn.execute("UPDATE agent_workflows SET status='PAUSED',updated_at=? WHERE id=?", (now, workflow_id))
    _emit(events, "agent.workflow.paused", workflow_id, step["id"], reason="dispatch_failed", execution_id=execution_id)
