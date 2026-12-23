"""Project endpoints."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import (
    PaginationDep,
    ProjectServiceDep,
    TaskEngineDep,
    require_auth,
)
from app.core.enums import ProjectStatus
from app.schemas.common import Page
from app.schemas.project import ProjectCreate, ProjectDetail, ProjectRead, ProjectUpdate
from app.schemas.task import TaskRead

logger = logging.getLogger(__name__)
router = APIRouter(
    prefix="/projects", tags=["projects"], dependencies=[Depends(require_auth)]
)


@router.post(
    "",
    response_model=ProjectRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a project",
)
def create_project(payload: ProjectCreate, service: ProjectServiceDep) -> ProjectRead:
    return ProjectRead.model_validate(service.create(payload))


@router.get("", response_model=Page[ProjectRead], summary="List projects")
def list_projects(
    service: ProjectServiceDep,
    page: PaginationDep,
    project_status: Annotated[
        ProjectStatus | None, Query(alias="status", description="Filter by project status")
    ] = None,
    search: Annotated[str | None, Query(max_length=200, description="Match name, key or description")] = None,
) -> Page[ProjectRead]:
    limit, offset = page
    projects, total = service.list(status=project_status, search=search, limit=limit, offset=offset)
    return Page[ProjectRead](
        items=[ProjectRead.model_validate(p) for p in projects],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{project_id}", response_model=ProjectDetail, summary="Retrieve a project")
def get_project(project_id: str, service: ProjectServiceDep) -> ProjectDetail:
    project = service.get(project_id)
    counts = service.task_counts(project_id)
    return ProjectDetail(
        **ProjectRead.model_validate(project).model_dump(),
        task_counts=counts,
        open_task_count=service.count_open_tasks(project_id),
    )


@router.patch("/{project_id}", response_model=ProjectRead, summary="Update a project")
def update_project(
    project_id: str, payload: ProjectUpdate, service: ProjectServiceDep
) -> ProjectRead:
    return ProjectRead.model_validate(service.update(project_id, payload))


@router.post("/{project_id}/archive", response_model=ProjectRead, summary="Archive a project")
def archive_project(
    project_id: str,
    service: ProjectServiceDep,
    force: Annotated[
        bool, Query(description="Archive even if the project still has unfinished tasks")
    ] = False,
) -> ProjectRead:
    return ProjectRead.model_validate(service.archive(project_id, force=force))


@router.get(
    "/{project_id}/tasks",
    response_model=Page[TaskRead],
    summary="List tasks belonging to a project",
)
def list_project_tasks(
    project_id: str,
    service: ProjectServiceDep,
    tasks: TaskEngineDep,
    page: PaginationDep,
) -> Page[TaskRead]:
    service.get(project_id)  # ensures a 404 for an unknown project
    limit, offset = page
    items, total = tasks.list(project_id=project_id, limit=limit, offset=offset)
    return Page[TaskRead](
        items=[TaskRead.model_validate(t) for t in items],
        total=total,
        limit=limit,
        offset=offset,
    )
