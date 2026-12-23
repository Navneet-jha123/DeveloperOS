"""Domain entities and row mapping helpers.

These are lightweight dataclasses, deliberately decoupled from the HTTP layer so
the task engine and future workers can use them without FastAPI.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any

from app.core.utils import loads


@dataclass(slots=True)
class Project:
    id: str
    key: str
    name: str
    description: str
    status: str
    repository_url: str | None
    local_path: str | None
    tags: list[str]
    metadata: dict[str, Any]
    created_at: str
    updated_at: str
    archived_at: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Project":
        return cls(
            id=row["id"],
            key=row["key"],
            name=row["name"],
            description=row["description"],
            status=row["status"],
            repository_url=row["repository_url"],
            local_path=row["local_path"],
            tags=loads(row["tags"], []),
            metadata=loads(row["metadata"], {}),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            archived_at=row["archived_at"],
        )


@dataclass(slots=True)
class Task:
    id: str
    project_id: str
    module_key: str | None
    title: str
    description: str
    priority: str
    due_at: str | None
    status: str
    assigned_agent: str | None
    attempts: int
    error_code: str | None
    error_message: str | None
    result: dict[str, Any]
    metadata: dict[str, Any]
    created_at: str
    updated_at: str
    started_at: str | None
    finished_at: str | None
    cancelled_at: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Task":
        return cls(
            id=row["id"],
            project_id=row["project_id"],
            module_key=row["module_key"],
            title=row["title"],
            description=row["description"],
            priority=row["priority"],
            due_at=row["due_at"],
            status=row["status"],
            assigned_agent=row["assigned_agent"],
            attempts=row["attempts"],
            error_code=row["error_code"],
            error_message=row["error_message"],
            result=loads(row["result"], {}),
            metadata=loads(row["metadata"], {}),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            cancelled_at=row["cancelled_at"],
        )


@dataclass(slots=True)
class TaskEvent:
    id: int
    task_id: str
    event_type: str
    from_status: str | None
    to_status: str | None
    actor: str
    message: str
    payload: dict[str, Any]
    created_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "TaskEvent":
        return cls(
            id=row["id"],
            task_id=row["task_id"],
            event_type=row["event_type"],
            from_status=row["from_status"],
            to_status=row["to_status"],
            actor=row["actor"],
            message=row["message"],
            payload=loads(row["payload"], {}),
            created_at=row["created_at"],
        )


@dataclass(slots=True)
class AuditEntry:
    actor: str
    action: str
    entity_type: str
    entity_id: str | None
    outcome: str = "SUCCESS"
    detail: dict[str, Any] = field(default_factory=dict)
    source: str = "backend"
