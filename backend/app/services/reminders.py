"""Durable one-shot reminder scheduling and delivery."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timezone

from app.core.errors import AppError, ConflictError, NotFoundError, ProjectArchivedError
from app.core.utils import new_id, utc_now, utc_now_iso
from app.database.connection import Database
from app.models.entities import AuditEntry
from app.services.audit import AuditService
from app.services.events import EventService


@dataclass(slots=True)
class Reminder:
    id: str
    project_id: str | None
    task_id: str | None
    opportunity_id: str | None
    created_by: str
    title: str
    body: str
    due_at: str
    status: str
    created_at: str
    updated_at: str
    delivered_at: str | None
    cancelled_at: str | None
    delivery_event_seq: int | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Reminder":
        return cls(
            id=str(row["id"]),
            project_id=row["project_id"],
            task_id=row["task_id"],
            opportunity_id=row["opportunity_id"],
            created_by=str(row["created_by"]),
            title=str(row["title"]),
            body=str(row["body"]),
            due_at=str(row["due_at"]),
            status=str(row["status"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            delivered_at=row["delivered_at"],
            cancelled_at=row["cancelled_at"],
            delivery_event_seq=int(row["delivery_event_seq"]) if row["delivery_event_seq"] is not None else None,
        )


class ReminderService:
    def __init__(self, db: Database, audit: AuditService, events: EventService) -> None:
        self._db = db
        self._audit = audit
        self._events = events

    def create(
        self,
        *,
        title: str,
        body: str,
        due_at: datetime,
        created_by: str,
        project_id: str | None = None,
        task_id: str | None = None,
        opportunity_id: str | None = None,
    ) -> Reminder:
        with self._db.transaction() as conn:
            reminder_id, due_text, project_id, event = self.create_in_transaction(
                conn,
                title=title,
                body=body,
                due_at=due_at,
                created_by=created_by,
                project_id=project_id,
                task_id=task_id,
                opportunity_id=opportunity_id,
            )
        self.publish_created(
            reminder_id=reminder_id,
            due_at=due_text,
            created_by=created_by,
            project_id=project_id,
            task_id=task_id,
            opportunity_id=opportunity_id,
            event=event,
        )
        return self.get(reminder_id)

    def create_in_transaction(
        self,
        conn: sqlite3.Connection,
        *,
        title: str,
        body: str,
        due_at: datetime,
        created_by: str,
        project_id: str | None = None,
        task_id: str | None = None,
        opportunity_id: str | None = None,
        reminder_id: str | None = None,
    ) -> tuple[str, str, str | None, dict[str, object]]:
        """Create a reminder row and event inside a caller-owned transaction."""
        if due_at.tzinfo is None or due_at.utcoffset() is None:
            raise AppError("Reminder due_at must include a timezone offset.", status_code=422, code="REMINDER_TIMEZONE_REQUIRED")
        if opportunity_id:
            opportunity = conn.execute(
                "SELECT id,deadline,project_id FROM opportunities WHERE id=?",
                (opportunity_id,),
            ).fetchone()
            if opportunity is None:
                raise NotFoundError("Opportunity not found", code="OPPORTUNITY_NOT_FOUND")
            if opportunity["deadline"] and due_at.date() > date.fromisoformat(str(opportunity["deadline"])):
                raise AppError(
                    "An opportunity reminder must be scheduled on or before its recorded deadline.",
                    status_code=422,
                    code="REMINDER_AFTER_OPPORTUNITY_DEADLINE",
                )
            opportunity_project = opportunity["project_id"]
            if opportunity_project and project_id and project_id != opportunity_project:
                raise AppError(
                    "Reminder project must match its linked opportunity.",
                    status_code=422,
                    code="REMINDER_SCOPE_MISMATCH",
                )
            if opportunity_project:
                project_id = str(opportunity_project)
        due = due_at.astimezone(timezone.utc)
        if due <= utc_now():
            raise AppError("Reminder due_at must be in the future.", status_code=422, code="REMINDER_TIME_NOT_FUTURE")
        clean_title = title.strip()
        if not clean_title:
            raise AppError("Reminder title is required.", status_code=422, code="REMINDER_TITLE_REQUIRED")

        if task_id:
            task = conn.execute("SELECT id,project_id FROM tasks WHERE id=?", (task_id,)).fetchone()
            if task is None:
                raise NotFoundError("Task not found", code="TASK_NOT_FOUND")
            if project_id and project_id != task["project_id"]:
                raise AppError("Reminder project must match its linked task.", status_code=422, code="REMINDER_SCOPE_MISMATCH")
            project_id = str(task["project_id"])
        if project_id:
            project = conn.execute("SELECT id,status FROM projects WHERE id=?", (project_id,)).fetchone()
            if project is None:
                raise NotFoundError("Project not found", code="PROJECT_NOT_FOUND")
            if project["status"] != "ACTIVE":
                raise ProjectArchivedError("Cannot attach a reminder to an archived project", code="PROJECT_ARCHIVED")

        reminder_id = reminder_id or new_id("rem")
        now = utc_now_iso()
        due_text = due.isoformat(timespec="milliseconds")
        conn.execute(
            "INSERT INTO reminders(id,project_id,task_id,opportunity_id,created_by,title,body,due_at,status,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,'SCHEDULED',?,?)",
            (reminder_id, project_id, task_id, opportunity_id, created_by, clean_title, body.strip(), due_text, now, now),
        )
        event = self._events.append_in_transaction(
            conn,
            channel="reminder",
            event_type="reminder.created",
            payload={"reminder_id": reminder_id, "due_at": due_text, "opportunity_id": opportunity_id},
        )
        return reminder_id, due_text, project_id, event

    def publish_created(
        self,
        *,
        reminder_id: str,
        due_at: str,
        created_by: str,
        project_id: str | None,
        task_id: str | None,
        opportunity_id: str | None = None,
        event: dict[str, object],
    ) -> None:
        """Fan out and audit a reminder inserted in a committed transaction."""
        self._events.publish(event)
        self._audit.record(AuditEntry(
            actor=created_by, action="reminder.create", entity_type="reminder",
            entity_id=reminder_id, detail={"project_id": project_id, "task_id": task_id, "opportunity_id": opportunity_id, "due_at": due_at},
        ))

    def get(self, reminder_id: str) -> Reminder:
        row = self._db.fetch_one("SELECT * FROM reminders WHERE id=?", (reminder_id,))
        if row is None:
            raise NotFoundError("Reminder not found", code="REMINDER_NOT_FOUND")
        return Reminder.from_row(row)

    def list(self, *, status: str | None = None, project_id: str | None = None, limit: int = 50, offset: int = 0) -> tuple[list[Reminder], int]:
        clauses: list[str] = []
        params: list[object] = []
        if status:
            clauses.append("status=?")
            params.append(status)
        if project_id:
            clauses.append("project_id=?")
            params.append(project_id)
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        total_row = self._db.fetch_one(f"SELECT COUNT(*) AS n FROM reminders {where}", tuple(params))
        rows = self._db.fetch_all(
            f"SELECT * FROM reminders {where} ORDER BY due_at ASC,id ASC LIMIT ? OFFSET ?",
            tuple([*params, limit, offset]),
        )
        return [Reminder.from_row(row) for row in rows], int(total_row["n"]) if total_row else 0

    def cancel(self, reminder_id: str, *, actor: str) -> Reminder:
        before = self.get(reminder_id)
        if before.status == "CANCELLED":
            return before
        if before.status == "DELIVERED":
            raise ConflictError("A delivered reminder cannot be cancelled.", code="REMINDER_ALREADY_DELIVERED")

        with self._db.transaction() as conn:
            due_at, event = self.cancel_in_transaction(conn, reminder_id=reminder_id)
        if event:
            self.publish_cancelled(reminder_id=reminder_id, actor=actor, due_at=due_at, event=event)
        current = self.get(reminder_id)
        if current.status == "DELIVERED":
            raise ConflictError("Reminder was delivered before cancellation.", code="REMINDER_ALREADY_DELIVERED")
        return current

    def cancel_in_transaction(
        self,
        conn: sqlite3.Connection,
        *,
        reminder_id: str,
    ) -> tuple[str | None, dict[str, object] | None]:
        """Cancel a scheduled reminder inside a caller-owned transaction."""
        row = conn.execute("SELECT due_at FROM reminders WHERE id=?", (reminder_id,)).fetchone()
        if row is None:
            raise NotFoundError("Reminder not found", code="REMINDER_NOT_FOUND")
        now = utc_now_iso()
        changed = conn.execute(
            "UPDATE reminders SET status='CANCELLED',cancelled_at=?,updated_at=? "
            "WHERE id=? AND status='SCHEDULED'",
            (now, now, reminder_id),
        ).rowcount
        event = self._events.append_in_transaction(
            conn,
            channel="reminder",
            event_type="reminder.cancelled",
            payload={"reminder_id": reminder_id},
        ) if changed else None
        return str(row["due_at"]), event

    def publish_cancelled(
        self,
        *,
        reminder_id: str,
        actor: str,
        due_at: str | None,
        event: dict[str, object],
    ) -> None:
        """Fan out and audit a cancellation from a committed transaction."""
        self._events.publish(event)
        self._audit.record(AuditEntry(
            actor=actor, action="reminder.cancel", entity_type="reminder",
            entity_id=reminder_id, detail={"due_at": due_at},
        ))

    def deliver_due(self, *, now: datetime | None = None, limit: int = 100) -> int:
        """Atomically mark due reminders delivered with event and inbox rows."""
        now_dt = (now or utc_now()).astimezone(timezone.utc)
        now_text = now_dt.isoformat(timespec="milliseconds")
        candidates = self._db.fetch_all(
            "SELECT id,created_by,title,body,due_at FROM reminders "
            "WHERE status='SCHEDULED' AND due_at<=? ORDER BY due_at,id LIMIT ?",
            (now_text, limit),
        )
        delivered = 0
        for candidate in candidates:
            reminder_id = str(candidate["id"])
            timestamp = utc_now_iso()
            event: dict[str, object] | None = None
            with self._db.transaction() as conn:
                changed = conn.execute(
                    "UPDATE reminders SET status='DELIVERED',delivered_at=?,updated_at=? "
                    "WHERE id=? AND status='SCHEDULED' AND due_at<=?",
                    (timestamp, timestamp, reminder_id, now_text),
                ).rowcount
                if changed:
                    display_body = str(candidate["body"]) or "A scheduled reminder is due."
                    event = self._events.append_in_transaction(
                        conn,
                        channel="reminder",
                        event_type="reminder.due",
                        payload={"reminder_id": reminder_id, "due_at": str(candidate["due_at"])},
                        notification_override=(
                            "reminder", "info", str(candidate["title"]), display_body,
                            "reminder", reminder_id,
                        ),
                    )
                    conn.execute(
                        "UPDATE reminders SET delivery_event_seq=? WHERE id=?",
                        (int(event["seq"]), reminder_id),
                    )
            if event is not None:
                self._events.publish(event)
                self._audit.record(AuditEntry(
                    actor="system", action="reminder.deliver", entity_type="reminder",
                    entity_id=reminder_id, detail={"due_at": str(candidate["due_at"]), "event_seq": event["seq"]},
                ))
                delivered += 1
        return delivered
