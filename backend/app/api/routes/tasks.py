"""Task endpoints, including lifecycle transitions and history."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import PaginationDep, TaskEngineDep, require_auth
from app.core.enums import TaskPriority, TaskStatus
from app.schemas.common import Page
from app.schemas.task import (
    TaskCancel,
    TaskCreate,
    TaskEventRead,
    TaskRead,
    TaskTransition,
    TaskUpdate,
)
from app.task_engine.state_machine import allowed_transitions

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/tasks", tags=["tasks"], dependencies=[Depends(require_auth)])


def _to_read(task) -> TaskRead:
    read = TaskRead.model_validate(task)
    read.allowed_transitions = allowed_transitions(task.status)
    return read


@router.post(
    "",
    response_model=TaskRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a task",
)
def create_task(
    payload: TaskCreate,
    project_id: Annotated[str, Query(description="Owning project id")],
    engine: TaskEngineDep,
) -> TaskRead:
    return _to_read(engine.create(project_id, payload))


@router.get("", response_model=Page[TaskRead], summary="List tasks")
def list_tasks(
    engine: TaskEngineDep,
    page: PaginationDep,
    project_id: Annotated[str | None, Query(description="Filter by project")] = None,
    task_status: Annotated[
        TaskStatus | None, Query(alias="status", description="Filter by task status")
    ] = None,
    priority: Annotated[TaskPriority | None, Query(description="Filter by priority")] = None,
) -> Page[TaskRead]:
    limit, offset = page
    items, total = engine.list(
        project_id=project_id, status=task_status, priority=priority, limit=limit, offset=offset
    )
    return Page[TaskRead](
        items=[_to_read(t) for t in items], total=total, limit=limit, offset=offset
    )


@router.get("/{task_id}", response_model=TaskRead, summary="Retrieve a task")
def get_task(task_id: str, engine: TaskEngineDep) -> TaskRead:
    return _to_read(engine.get(task_id))


@router.patch("/{task_id}", response_model=TaskRead, summary="Update task fields")
def update_task(task_id: str, payload: TaskUpdate, engine: TaskEngineDep) -> TaskRead:
    return _to_read(engine.update(task_id, payload))


@router.post("/{task_id}/transition", response_model=TaskRead, summary="Change task status")
def transition_task(
    task_id: str, payload: TaskTransition, engine: TaskEngineDep
) -> TaskRead:
    return _to_read(engine.transition(task_id, payload))


@router.post("/{task_id}/cancel", response_model=TaskRead, summary="Cancel a task")
def cancel_task(task_id: str, payload: TaskCancel, engine: TaskEngineDep) -> TaskRead:
    return _to_read(engine.cancel(task_id, payload))


@router.get(
    "/{task_id}/events",
    response_model=list[TaskEventRead],
    summary="Retrieve the task event history",
)
def task_history(
    task_id: str,
    engine: TaskEngineDep,
    limit: Annotated[int, Query(ge=1, le=1000, description="Maximum events to return")] = 200,
) -> list[TaskEventRead]:
    return [TaskEventRead.model_validate(event) for event in engine.history(task_id, limit=limit)]
