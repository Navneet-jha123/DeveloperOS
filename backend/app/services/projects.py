"""Project service: create, read, update and archive projects."""

from __future__ import annotations

import json
import logging
import sqlite3

from app.core.enums import ProjectStatus, TaskStatus
from app.core.errors import (
    ConflictError,
    NotFoundError,
    ProjectArchivedError,
    ProjectHasActiveTasksError,
)
from app.core.utils import new_id, slugify, utc_now_iso
from app.database.connection import Database
from app.models.entities import AuditEntry, Project
from app.schemas.project import ProjectCreate, ProjectUpdate
from app.services.audit import AuditService
from app.task_engine.state_machine import TERMINAL_STATES

logger = logging.getLogger(__name__)

_NOT_ARCHIVED = "p.status = 'ACTIVE'"


class ProjectService:
    def __init__(self, db: Database, audit: AuditService) -> None:
        self._db = db
        self._audit = audit

    # ------------------------------------------------------------------ create
    def create(self, payload: ProjectCreate) -> Project:
        now = utc_now_iso()
        project_id = new_id("prj")
        base_key = payload.key or slugify(payload.name)

        with self._db.transaction() as conn:
            key = self._unique_key(conn, base_key)
            conn.execute(
                "INSERT INTO projects (id, key, name, description, status, repository_url, "
                "local_path, tags, metadata, created_at, updated_at, archived_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
                (
                    project_id,
                    key,
                    payload.name,
                    payload.description,
                    ProjectStatus.ACTIVE.value,
                    payload.repository_url,
                    payload.local_path,
                    json.dumps(payload.tags, ensure_ascii=False),
                    json.dumps(payload.metadata, ensure_ascii=False, separators=(",", ":")),
                    now,
                    now,
                ),
            )

        logger.info("Created project %s (%s)", key, project_id)
        self._audit.record(
            AuditEntry(
                actor="user",
                action="project.create",
                entity_type="project",
                entity_id=project_id,
                detail={"key": key, "name": payload.name},
            )
        )
        return self.get(project_id)

    # -------------------------------------------------------------------- read
    def get(self, project_id: str, *, include_archived: bool = True) -> Project:
        sql = "SELECT * FROM projects WHERE id = ?"
        params: tuple = (project_id,)
        if not include_archived:
            sql += " AND status = 'ACTIVE'"
        row = self._db.fetch_one(sql, params)
        if row is None:
            raise NotFoundError(f"Project {project_id} not found", code="PROJECT_NOT_FOUND")
        return Project.from_row(row)

    def get_by_key(self, key: str) -> Project:
        row = self._db.fetch_one("SELECT * FROM projects WHERE key = ?", (key,))
        if row is None:
            raise NotFoundError(f"Project with key '{key}' not found", code="PROJECT_NOT_FOUND")
        return Project.from_row(row)

    def list(
        self,
        *,
        status: ProjectStatus | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Project], int]:
        clauses: list[str] = []
        params: list[object] = []

        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        if search:
            clauses.append("(name LIKE ? OR key LIKE ? OR description LIKE ?)")
            needle = f"%{search.strip()}%"
            params.extend([needle, needle, needle])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        total_row = self._db.fetch_one(f"SELECT COUNT(*) AS n FROM projects {where}", tuple(params))
        total = int(total_row["n"]) if total_row else 0

        rows = self._db.fetch_all(
            f"SELECT * FROM projects {where} ORDER BY updated_at DESC, created_at DESC "
            "LIMIT ? OFFSET ?",
            tuple([*params, limit, offset]),
        )
        return [Project.from_row(row) for row in rows], total

    # ------------------------------------------------------------------ update
    def update(self, project_id: str, payload: ProjectUpdate) -> Project:
        project = self.get(project_id)
        if project.status == ProjectStatus.ARCHIVED.value:
            raise ProjectArchivedError(
                "Archived projects are read-only; restore is not supported yet",
                code="PROJECT_ARCHIVED",
            )

        changes = payload.model_dump(exclude_unset=True)
        if not changes:
            return project

        assignments: list[str] = []
        params: list[object] = []
        for field_name, value in changes.items():
            if field_name == "tags":
                assignments.append("tags = ?")
                params.append(json.dumps(value, ensure_ascii=False))
            elif field_name == "metadata":
                assignments.append("metadata = ?")
                params.append(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
            else:
                assignments.append(f"{field_name} = ?")
                params.append(value)

        assignments.append("updated_at = ?")
        params.append(utc_now_iso())
        params.append(project_id)

        self._db.execute(
            f"UPDATE projects SET {', '.join(assignments)} WHERE id = ?", tuple(params)
        )
        logger.info("Updated project %s fields=%s", project_id, sorted(changes))
        self._audit.record(
            AuditEntry(
                actor="user",
                action="project.update",
                entity_type="project",
                entity_id=project_id,
                detail={"fields": sorted(changes)},
            )
        )
        return self.get(project_id)

    # ----------------------------------------------------------------- archive
    def archive(self, project_id: str, *, force: bool = False) -> Project:
        """Archive a project.

        Archiving is a soft, reversible-in-principle operation: nothing is
        deleted. It is refused while the project still has non-terminal tasks
        unless ``force`` is set, because silently orphaning running work is how
        projects lose track of what was happening.
        """
        project = self.get(project_id)
        if project.status == ProjectStatus.ARCHIVED.value:
            raise ConflictError("Project is already archived", code="PROJECT_ALREADY_ARCHIVED")

        open_tasks = self.count_open_tasks(project_id)
        if open_tasks and not force:
            raise ProjectHasActiveTasksError(
                f"Project has {open_tasks} unfinished task(s); cancel them or pass force=true",
                details={"open_task_count": open_tasks},
            )

        now = utc_now_iso()
        self._db.execute(
            "UPDATE projects SET status = ?, archived_at = ?, updated_at = ? WHERE id = ?",
            (ProjectStatus.ARCHIVED.value, now, now, project_id),
        )
        logger.info("Archived project %s (force=%s, open_tasks=%s)", project_id, force, open_tasks)
        self._audit.record(
            AuditEntry(
                actor="user",
                action="project.archive",
                entity_type="project",
                entity_id=project_id,
                detail={"forced": force, "open_task_count": open_tasks},
            )
        )
        return self.get(project_id)

    # ------------------------------------------------------------------ counts
    def count_open_tasks(self, project_id: str) -> int:
        terminal = sorted(status.value for status in TERMINAL_STATES)
        placeholders = ", ".join("?" for _ in terminal)
        row = self._db.fetch_one(
            f"SELECT COUNT(*) AS n FROM tasks WHERE project_id = ? AND status NOT IN ({placeholders})",
            tuple([project_id, *terminal]),
        )
        return int(row["n"]) if row else 0

    def task_counts(self, project_id: str) -> dict[str, int]:
        rows = self._db.fetch_all(
            "SELECT status, COUNT(*) AS n FROM tasks WHERE project_id = ? GROUP BY status",
            (project_id,),
        )
        counts = {status.value: 0 for status in TaskStatus}
        for row in rows:
            counts[str(row["status"])] = int(row["n"])
        return counts

    # ------------------------------------------------------------------ helper
    @staticmethod
    def _unique_key(conn: sqlite3.Connection, base: str) -> str:
        candidate = base
        suffix = 2
        while conn.execute("SELECT 1 FROM projects WHERE key = ?", (candidate,)).fetchone():
            candidate = f"{base}-{suffix}"
            suffix += 1
            if suffix > 1000:  # pragma: no cover - pathological
                raise ConflictError("Unable to derive a unique project key")
        return candidate
