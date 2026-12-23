"""Persistent inbox operations for safe, event-backed notifications."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from app.core.errors import NotFoundError
from app.core.utils import new_id, utc_now_iso
from app.database.connection import Database
from app.models.entities import AuditEntry
from app.services.audit import AuditService


@dataclass(slots=True)
class Notification:
    id: str
    event_seq: int
    category: str
    tone: str
    title: str
    body: str
    source_type: str
    source_id: str | None
    created_at: str
    read_at: str | None
    dismissed_at: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Notification":
        return cls(
            id=str(row["id"]),
            event_seq=int(row["event_seq"]),
            category=str(row["category"]),
            tone=str(row["tone"]),
            title=str(row["title"]),
            body=str(row["body"]),
            source_type=str(row["source_type"]),
            source_id=row["source_id"],
            created_at=str(row["created_at"]),
            read_at=row["read_at"],
            dismissed_at=row["dismissed_at"],
        )


class NotificationService:
    def __init__(self, db: Database, audit: AuditService) -> None:
        self._db = db
        self._audit = audit

    def list(self, *, unread_only: bool = False, limit: int = 50, offset: int = 0) -> tuple[list[Notification], int, int]:
        clauses = ["dismissed_at IS NULL"]
        if unread_only:
            clauses.append("read_at IS NULL")
        where = " AND ".join(clauses)
        total_row = self._db.fetch_one(f"SELECT COUNT(*) AS n FROM notifications WHERE {where}")
        unread_row = self._db.fetch_one(
            "SELECT COUNT(*) AS n FROM notifications WHERE dismissed_at IS NULL AND read_at IS NULL"
        )
        rows = self._db.fetch_all(
            "SELECT * FROM notifications WHERE " + where + " ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",
            (limit, offset),
        )
        return (
            [Notification.from_row(row) for row in rows],
            int(total_row["n"]) if total_row else 0,
            int(unread_row["n"]) if unread_row else 0,
        )

    def unread_count(self) -> int:
        row = self._db.fetch_one(
            "SELECT COUNT(*) AS n FROM notifications WHERE dismissed_at IS NULL AND read_at IS NULL"
        )
        return int(row["n"]) if row else 0

    def get(self, notification_id: str) -> Notification:
        row = self._db.fetch_one("SELECT * FROM notifications WHERE id=?", (notification_id,))
        if row is None:
            raise NotFoundError("Notification not found", code="NOTIFICATION_NOT_FOUND")
        return Notification.from_row(row)

    def mark_read(self, notification_id: str, *, actor: str) -> Notification:
        before = self.get(notification_id)
        if before.read_at is None:
            now = utc_now_iso()
            self._db.execute(
                "UPDATE notifications SET read_at=? WHERE id=? AND read_at IS NULL",
                (now, notification_id),
            )
            self._audit.record(AuditEntry(
                actor=actor, action="notification.read", entity_type="notification",
                entity_id=notification_id, detail={"event_seq": before.event_seq},
            ))
        return self.get(notification_id)

    def mark_all_read(self, *, actor: str) -> int:
        now = utc_now_iso()
        with self._db.transaction() as conn:
            count = conn.execute(
                "UPDATE notifications SET read_at=? WHERE dismissed_at IS NULL AND read_at IS NULL",
                (now,),
            ).rowcount
        if count:
            self._audit.record(AuditEntry(
                actor=actor, action="notification.read_all", entity_type="notification", entity_id=None,
                detail={"updated_count": count},
            ))
        return count

    def dismiss(self, notification_id: str, *, actor: str) -> Notification:
        before = self.get(notification_id)
        if before.dismissed_at is None:
            now = utc_now_iso()
            self._db.execute(
                "UPDATE notifications SET dismissed_at=? WHERE id=? AND dismissed_at IS NULL",
                (now, notification_id),
            )
            self._audit.record(AuditEntry(
                actor=actor, action="notification.dismiss", entity_type="notification",
                entity_id=notification_id, detail={"event_seq": before.event_seq},
            ))
        return self.get(notification_id)
