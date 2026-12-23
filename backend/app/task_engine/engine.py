"""Task engine service.

For this milestone the task engine manages *records*, not execution. It is
responsible for:

* creating tasks in the ``CREATED`` state,
* validating and applying lifecycle transitions,
* appending an immutable event for every change,
* cancelling tasks safely,
* reconciling tasks that were in flight when the process stopped.

Every state change happens inside one transaction together with its event row,
so the event history can never disagree with the task status.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any

from app.core.enums import TaskEventType, TaskPriority, TaskStatus
from app.core.errors import (
    ConflictError,
    InvalidTransitionError,
    NotFoundError,
    ProjectArchivedError,
)
from app.core.utils import new_id, utc_now_iso
from app.database.connection import Database
from app.models.entities import AuditEntry, Task, TaskEvent
from app.schemas.task import TaskCancel, TaskCreate, TaskTransition, TaskUpdate
from app.services.audit import AuditService
from app.services.events import EventService
from app.task_engine.state_machine import (
    IN_FLIGHT_STATES,
    allowed_transitions,
    can_cancel,
    validate_transition,
)

logger = logging.getLogger(__name__)

_STATUS_FILTERS = ", ".join(f"'{status.value}'" for status in TaskStatus)


class TaskEngine:
    def __init__(self, db: Database, audit: AuditService, events: EventService | None = None) -> None:
        self._db = db
        self._audit = audit
        self._events = events

    # ------------------------------------------------------------------ create
    def create(self, project_id: str, payload: TaskCreate) -> Task:
        project = self._db.fetch_one("SELECT id, status FROM projects WHERE id = ?", (project_id,))
        if project is None:
            raise NotFoundError(f"Project {project_id} not found", code="PROJECT_NOT_FOUND")
        if project["status"] != "ACTIVE":
            raise ProjectArchivedError(
                "Cannot create tasks in an archived project", code="PROJECT_ARCHIVED"
            )

        if payload.module_key is not None:
            module = self._db.fetch_one(
                "SELECT key FROM modules WHERE key = ?", (payload.module_key,)
            )
            if module is None:
                raise NotFoundError(
                    f"Module '{payload.module_key}' not found", code="MODULE_NOT_FOUND"
                )

        now = utc_now_iso()
        task_id = new_id("tsk")

        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO tasks (id, project_id, module_key, title, description, priority, due_at, "
                "status, assigned_agent, attempts, error_code, error_message, result, metadata, "
                "created_at, updated_at, started_at, finished_at, cancelled_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, NULL, '{}', ?, ?, ?, NULL, NULL, NULL)",
                (
                    task_id,
                    project_id,
                    payload.module_key,
                    payload.title,
                    payload.description,
                    TaskPriority(payload.priority).value,
                    _iso_deadline(payload.due_at),
                    TaskStatus.CREATED.value,
                    payload.assigned_agent,
                    json.dumps(payload.metadata, ensure_ascii=False, separators=(",", ":")),
                    now,
                    now,
                ),
            )
            self._append_event(
                conn,
                task_id=task_id,
                event_type=TaskEventType.CREATED,
                from_status=None,
                to_status=TaskStatus.CREATED,
                actor="user",
                message="Task created",
                payload={"priority": payload.priority.value},
            )
            self._touch_project(conn, project_id, now)

        logger.info("Created task %s in project %s", task_id, project_id)
        self._audit.record(
            AuditEntry(
                actor="user",
                action="task.create",
                entity_type="task",
                entity_id=task_id,
                detail={"project_id": project_id, "priority": payload.priority.value},
            )
        )
        return self.get(task_id)

    def create_from_learning_step(self, step_id: str) -> tuple[Task, bool]:
        """Create or return the central task linked to one learning step.

        The learning-step foreign-key update, task row and initial task event
        share one SQLite write transaction, so retries cannot create duplicate
        tasks and a failed link cannot leave an orphan.
        """
        now = utc_now_iso()
        task_id: str | None = None
        created = False
        with self._db.transaction() as conn:
            step = conn.execute(
                "SELECT s.id,s.title,s.description,s.task_id,p.id AS plan_id,p.objective,p.project_id,pr.status AS project_status "
                "FROM learning_steps s JOIN learning_plans p ON p.id=s.plan_id "
                "LEFT JOIN projects pr ON pr.id=p.project_id WHERE s.id=?",
                (step_id,),
            ).fetchone()
            if step is None:
                raise NotFoundError("Learning step not found", code="LEARNING_STEP_NOT_FOUND")
            if not step["project_id"]:
                raise ConflictError(
                    "Create a project-scoped learning plan before creating a task from this step",
                    code="LEARNING_TASK_REQUIRES_PROJECT",
                )
            if step["project_status"] != "ACTIVE":
                raise ProjectArchivedError("Cannot create a task for an archived learning project", code="PROJECT_ARCHIVED")
            if step["task_id"]:
                task_id = str(step["task_id"])
            else:
                task_id = new_id("tsk")
                title = str(step["title"]).strip()[:200] or "Learning practice"
                description = str(step["description"] or "").strip()
                if step["objective"]:
                    description = (description + "\n\nLearning objective: " + str(step["objective"])).strip()
                description = description[:8000]
                metadata = json.dumps(
                    {"learning_step_id": step_id, "learning_plan_id": step["plan_id"]},
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                conn.execute(
                    "INSERT INTO tasks (id,project_id,module_key,title,description,priority,status,assigned_agent,attempts,error_code,error_message,result,metadata,created_at,updated_at,started_at,finished_at,cancelled_at) "
                    "VALUES(?,?,'learning_manager',?,?,?,'CREATED',NULL,0,NULL,NULL,'{}',?,?,?,NULL,NULL,NULL)",
                    (task_id, step["project_id"], title, description, TaskPriority.MEDIUM.value, metadata, now, now),
                )
                self._append_event(
                    conn,
                    task_id=task_id,
                    event_type=TaskEventType.CREATED,
                    from_status=None,
                    to_status=TaskStatus.CREATED,
                    actor="user",
                    message="Task created from a learning practice step",
                    payload={"learning_step_id": step_id, "learning_plan_id": step["plan_id"]},
                )
                conn.execute("UPDATE learning_steps SET task_id=?,updated_at=? WHERE id=? AND task_id IS NULL", (task_id, now, step_id))
                self._touch_project(conn, str(step["project_id"]), now)
                created = True

        if created:
            self._audit.record(AuditEntry(actor="user", action="learning.step.create_task", entity_type="task", entity_id=task_id, detail={"step_id": step_id}))
        return self.get(str(task_id)), created

    # -------------------------------------------------------------------- read
    def get(self, task_id: str) -> Task:
        row = self._db.fetch_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if row is None:
            raise NotFoundError(f"Task {task_id} not found", code="TASK_NOT_FOUND")
        return Task.from_row(row)

    def list(
        self,
        *,
        project_id: str | None = None,
        status: TaskStatus | None = None,
        priority: TaskPriority | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Task], int]:
        clauses: list[str] = []
        params: list[object] = []

        if project_id is not None:
            clauses.append("project_id = ?")
            params.append(project_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        if priority is not None:
            clauses.append("priority = ?")
            params.append(priority.value)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        total_row = self._db.fetch_one(f"SELECT COUNT(*) AS n FROM tasks {where}", tuple(params))
        total = int(total_row["n"]) if total_row else 0

        rows = self._db.fetch_all(
            f"SELECT * FROM tasks {where} "
            "ORDER BY CASE priority "
            "WHEN 'CRITICAL' THEN 0 WHEN 'HIGH' THEN 1 WHEN 'MEDIUM' THEN 2 ELSE 3 END, "
            "created_at ASC LIMIT ? OFFSET ?",
            tuple([*params, limit, offset]),
        )
        return [Task.from_row(row) for row in rows], total

    def history(self, task_id: str, *, limit: int = 200) -> list[TaskEvent]:
        self.get(task_id)  # 404 for unknown tasks instead of an empty list
        rows = self._db.fetch_all(
            "SELECT * FROM task_events WHERE task_id = ? ORDER BY id ASC LIMIT ?",
            (task_id, limit),
        )
        return [TaskEvent.from_row(row) for row in rows]

    # ------------------------------------------------------------------ update
    def update(self, task_id: str, payload: TaskUpdate) -> Task:
        task = self.get(task_id)
        if task.status in (TaskStatus.COMPLETED.value, TaskStatus.CANCELLED.value):
            raise ConflictError(
                f"Task is {task.status} and can no longer be edited", code="TASK_READ_ONLY"
            )

        changes = payload.model_dump(exclude_unset=True)
        if not changes:
            return task

        assignments: list[str] = []
        params: list[object] = []
        for field_name, value in changes.items():
            if field_name == "metadata":
                assignments.append("metadata = ?")
                params.append(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
            elif field_name == "priority":
                assignments.append("priority = ?")
                params.append(TaskPriority(value).value)
            elif field_name == "due_at":
                assignments.append("due_at = ?")
                params.append(_iso_deadline(value))
            else:
                assignments.append(f"{field_name} = ?")
                params.append(value)

        now = utc_now_iso()
        assignments.append("updated_at = ?")
        params.extend([now, task_id])

        with self._db.transaction() as conn:
            conn.execute(f"UPDATE tasks SET {', '.join(assignments)} WHERE id = ?", tuple(params))
            self._append_event(
                conn,
                task_id=task_id,
                event_type=TaskEventType.UPDATED,
                from_status=TaskStatus(task.status),
                to_status=TaskStatus(task.status),
                actor="user",
                message="Task fields updated",
                payload={"fields": sorted(changes)},
            )

        logger.info("Updated task %s fields=%s", task_id, sorted(changes))
        self._audit.record(
            AuditEntry(
                actor="user",
                action="task.update",
                entity_type="task",
                entity_id=task_id,
                detail={"fields": sorted(changes)},
            )
        )
        return self.get(task_id)

    # -------------------------------------------------------------- transitions
    def transition(self, task_id: str, payload: TaskTransition) -> Task:
        task = self.get(task_id)
        current = TaskStatus(task.status)
        target = TaskStatus(payload.status)
        validate_transition(current, target)

        now = utc_now_iso()
        assignments = ["status = ?", "updated_at = ?"]
        params: list[Any] = [target.value, now]

        if target is TaskStatus.RUNNING:
            assignments.append("started_at = COALESCE(started_at, ?)")
            params.append(now)
            assignments.append("attempts = attempts + 1")
        if target in (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED):
            assignments.append("finished_at = ?")
            params.append(now)
        if target is TaskStatus.FAILED:
            assignments.append("error_code = ?")
            params.append(payload.error_code)
            assignments.append("error_message = ?")
            params.append(payload.error_message)
        if target in (TaskStatus.QUEUED, TaskStatus.PLANNING) and current is TaskStatus.INTERRUPTED:
            # A human deliberately re-queued an interrupted task: clear the stale
            # error context so the record reflects the new attempt.
            assignments.append("error_code = NULL")
            assignments.append("error_message = NULL")

        params.append(task_id)

        notification_event: dict[str, Any] | None = None
        with self._db.transaction() as conn:
            if target in (TaskStatus.DISPATCHED, TaskStatus.RUNNING):
                plan_id = task.metadata.get("plan_id")
                dependencies = task.metadata.get("depends_on_plan_steps", [])
                if plan_id and isinstance(dependencies, list) and dependencies:
                    pending = []
                    for ordinal in dependencies:
                        if isinstance(ordinal, bool) or not isinstance(ordinal, int) or ordinal < 0:
                            raise ConflictError(
                                "Plan task has invalid dependency metadata",
                                code="PLAN_DEPENDENCY_INVALID",
                            )
                        prerequisite = conn.execute(
                            "SELECT id,title,status FROM tasks WHERE project_id=? "
                            "AND json_extract(metadata,'$.plan_id')=? "
                            "AND json_extract(metadata,'$.ordinal')=?",
                            (task.project_id, plan_id, ordinal),
                        ).fetchone()
                        if prerequisite is None or prerequisite["status"] != TaskStatus.COMPLETED.value:
                            pending.append({
                                "ordinal": ordinal,
                                "task_id": prerequisite["id"] if prerequisite else None,
                                "title": prerequisite["title"] if prerequisite else None,
                                "status": prerequisite["status"] if prerequisite else "MISSING",
                            })
                    if pending:
                        raise ConflictError(
                            "Complete the prerequisite plan tasks before dispatching this task",
                            code="PLAN_DEPENDENCIES_INCOMPLETE",
                            details={"dependencies": pending},
                        )
            conn.execute(f"UPDATE tasks SET {', '.join(assignments)} WHERE id = ?", tuple(params))
            self._append_event(
                conn,
                task_id=task_id,
                event_type=TaskEventType.STATUS_CHANGED,
                from_status=current,
                to_status=target,
                actor=payload.actor,
                message=payload.message or f"Status changed to {target.value}",
                payload=self._transition_payload(payload),
            )
            notification_type = {
                TaskStatus.FAILED: "task.failed",
                TaskStatus.INTERRUPTED: "task.interrupted",
            }.get(target)
            if self._events and notification_type:
                notification_event = self._events.append_in_transaction(
                    conn,
                    channel="system",
                    event_type=notification_type,
                    task_id=task_id,
                    payload={"status": target.value},
                )
            self._touch_project(conn, task.project_id, now)

        if notification_event is not None and self._events is not None:
            self._events.publish(notification_event)

        logger.info("Task %s transitioned %s -> %s", task_id, current.value, target.value)
        self._audit.record(
            AuditEntry(
                actor=payload.actor,
                action="task.transition",
                entity_type="task",
                entity_id=task_id,
                detail={"from": current.value, "to": target.value},
            )
        )
        return self.get(task_id)

    # ------------------------------------------------------------------ cancel
    def cancel(self, task_id: str, payload: TaskCancel) -> Task:
        task = self.get(task_id)
        current = TaskStatus(task.status)

        if current is TaskStatus.CANCELLED:
            raise ConflictError("Task is already cancelled", code="TASK_ALREADY_CANCELLED")
        if not can_cancel(current):
            raise InvalidTransitionError(
                f"Task in status {current.value} cannot be cancelled",
                details={"from": current.value, "to": TaskStatus.CANCELLED.value},
            )

        now = utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE tasks SET status = ?, cancelled_at = ?, finished_at = ?, updated_at = ? "
                "WHERE id = ?",
                (TaskStatus.CANCELLED.value, now, now, now, task_id),
            )
            self._append_event(
                conn,
                task_id=task_id,
                event_type=TaskEventType.CANCELLED,
                from_status=current,
                to_status=TaskStatus.CANCELLED,
                actor=payload.actor,
                message=payload.reason or "Task cancelled",
                payload={"reason": payload.reason},
            )
            self._touch_project(conn, task.project_id, now)

        logger.info("Task %s cancelled", task_id)
        self._audit.record(
            AuditEntry(
                actor=payload.actor,
                action="task.cancel",
                entity_type="task",
                entity_id=task_id,
                detail={"from": current.value, "reason": payload.reason},
            )
        )
        return self.get(task_id)

    # --------------------------------------------------------------- recovery
    def reconcile_interrupted(self) -> list[str]:
        """Mark tasks left in flight by a previous process as INTERRUPTED.

        This never resumes work. A task that was ``RUNNING`` when the backend
        stopped may have partially executed, so re-running it automatically
        could double-apply side effects. Instead the record is moved to
        ``INTERRUPTED`` and a human must explicitly re-queue it, which is
        recorded as a separate transition.
        """
        in_flight = sorted(status.value for status in IN_FLIGHT_STATES)
        placeholders = ", ".join("?" for _ in in_flight)
        rows = self._db.fetch_all(
            f"SELECT * FROM tasks WHERE status IN ({placeholders})", tuple(in_flight)
        )
        if not rows:
            logger.info("Startup reconciliation: no in-flight tasks found")
            return []

        reconciled: list[str] = []
        now = utc_now_iso()
        for row in rows:
            previous = TaskStatus(row["status"])
            notification_event: dict[str, Any] | None = None
            with self._db.transaction() as conn:
                conn.execute(
                    "UPDATE tasks SET status = ?, updated_at = ?, error_code = ?, "
                    "error_message = ? WHERE id = ?",
                    (
                        TaskStatus.INTERRUPTED.value,
                        now,
                        "PROCESS_INTERRUPTED",
                        "The backend stopped while this task was in flight; it was not re-run automatically.",
                        row["id"],
                    ),
                )
                self._append_event(
                    conn,
                    task_id=row["id"],
                    event_type=TaskEventType.RECONCILED,
                    from_status=previous,
                    to_status=TaskStatus.INTERRUPTED,
                    actor="system",
                    message="Marked INTERRUPTED during startup reconciliation",
                    payload={"previous_status": previous.value, "action": "not_retried"},
                )
                if self._events:
                    notification_event = self._events.append_in_transaction(
                        conn,
                        channel="system",
                        event_type="task.interrupted",
                        task_id=str(row["id"]),
                        payload={"status": TaskStatus.INTERRUPTED.value, "reason": "PROCESS_INTERRUPTED"},
                    )
            if notification_event is not None and self._events is not None:
                self._events.publish(notification_event)
            reconciled.append(str(row["id"]))

        logger.warning("Startup reconciliation marked %s task(s) INTERRUPTED", len(reconciled))
        self._audit.record(
            AuditEntry(
                actor="system",
                action="task.reconcile",
                entity_type="task",
                entity_id=None,
                outcome="SUCCESS",
                detail={"task_ids": reconciled, "count": len(reconciled)},
                source="startup",
            )
        )
        return reconciled

    # ----------------------------------------------------------------- helpers
    @staticmethod
    def _append_event(
        conn: sqlite3.Connection,
        *,
        task_id: str,
        event_type: TaskEventType,
        from_status: TaskStatus | None,
        to_status: TaskStatus | None,
        actor: str,
        message: str,
        payload: dict[str, Any],
    ) -> None:
        conn.execute(
            "INSERT INTO task_events (task_id, event_type, from_status, to_status, actor, "
            "message, payload, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                task_id,
                event_type.value,
                from_status.value if from_status else None,
                to_status.value if to_status else None,
                actor,
                message,
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                utc_now_iso(),
            ),
        )

    @staticmethod
    def _touch_project(conn: sqlite3.Connection, project_id: str, now: str) -> None:
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))

    @staticmethod
    def _transition_payload(payload: TaskTransition) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if payload.error_code:
            data["error_code"] = payload.error_code
        if payload.error_message:
            data["error_message"] = payload.error_message
        return data


def with_allowed_transitions(task: Task) -> dict[str, Any]:
    """Serialise a task and attach the legal next statuses for convenience."""
    from dataclasses import asdict

    data = asdict(task)
    data["allowed_transitions"] = allowed_transitions(task.status)
    return data


def _iso_deadline(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat(timespec="milliseconds")
