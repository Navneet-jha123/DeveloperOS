"""Evidence-based learning review scheduling."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from app.core.errors import ConflictError, NotFoundError
from app.core.utils import new_id, utc_now, utc_now_iso
from app.database.connection import Database
from app.services.events import EventService
from app.services.reminders import ReminderService


class LearningReviewService:
    """Persist SM-2 review state and its revision/reminder atomically."""

    def __init__(self, db: Database, events: EventService, reminders: ReminderService) -> None:
        self._db = db
        self._events = events
        self._reminders = reminders

    def schedule_from_assessment(self, assessment_id: str, *, actor: str) -> dict[str, Any]:
        """Schedule or return the idempotent review for a latest assessment."""
        now = utc_now_iso()
        reminder_data: tuple[str, str, str | None, dict[str, object]] | None = None
        revision_event: dict[str, object] | None = None
        with self._db.transaction() as conn:
            assessment = conn.execute(
                "SELECT * FROM learning_assessments WHERE id=?", (assessment_id,)
            ).fetchone()
            if assessment is None:
                raise NotFoundError("Learning assessment not found", code="LEARNING_ASSESSMENT_NOT_FOUND")

            existing = conn.execute(
                "SELECT * FROM learning_revisions WHERE assessment_id=?", (assessment_id,)
            ).fetchone()
            if existing is not None:
                revision = self._revision(conn, str(existing["id"]))
                return {
                    "revision": revision,
                    "review": {
                        "quality": int(existing["review_quality"]),
                        "repetitions": int(existing["repetitions"]),
                        "interval_days": int(existing["interval_days"]),
                        "ease_factor": float(existing["ease_factor"]),
                        "next_due_at": str(existing["due_at"]),
                    },
                    "created": False,
                }

            latest = conn.execute(
                "SELECT id FROM learning_assessments WHERE skill_id=? ORDER BY rowid DESC LIMIT 1",
                (assessment["skill_id"],),
            ).fetchone()
            if latest is None or latest["id"] != assessment_id:
                raise ConflictError(
                    "Only the latest assessment for this skill can schedule the next review",
                    code="LEARNING_ASSESSMENT_STALE",
                )
            active_review = conn.execute(
                "SELECT id FROM learning_revisions WHERE skill_id=? AND status='SCHEDULED' LIMIT 1",
                (assessment["skill_id"],),
            ).fetchone()
            if active_review is not None:
                raise ConflictError(
                    "Complete or skip the scheduled review before scheduling another",
                    code="LEARNING_REVIEW_ALREADY_SCHEDULED",
                )

            previous = conn.execute(
                "SELECT repetitions,interval_days,ease_factor FROM learning_review_state WHERE skill_id=?",
                (assessment["skill_id"],),
            ).fetchone()
            old_repetitions = int(previous["repetitions"]) if previous else 0
            old_interval = int(previous["interval_days"]) if previous else 0
            old_ease = float(previous["ease_factor"]) if previous else 2.5
            quality = review_quality(int(assessment["score"]))
            repetitions, interval, ease = next_review_interval(
                repetitions=old_repetitions,
                interval_days=old_interval,
                ease_factor=old_ease,
                quality=quality,
            )
            due_day = date.today() + timedelta(days=interval)
            due_at = due_day.isoformat()
            local_due = datetime.combine(due_day, time(hour=9)).astimezone(timezone.utc)
            skill = conn.execute(
                "SELECT id,project_id,name FROM learning_skills WHERE id=?", (assessment["skill_id"],)
            ).fetchone()
            project_active = self._project_is_active(conn, skill["project_id"])

            revision_id = new_id("rev")
            title = f"Spaced review: {skill['name']}"
            reminder_id: str | None = None
            if local_due > utc_now() and project_active:
                reminder_data = self._reminders.create_in_transaction(
                    conn,
                    title=title,
                    body=f"Review based on your latest {assessment['score']}/100 assessment.",
                    due_at=local_due,
                    created_by=actor,
                    project_id=str(skill["project_id"]) if skill["project_id"] else None,
                )
                reminder_id = reminder_data[0]
            conn.execute(
                "INSERT INTO learning_revisions("
                "id,skill_id,plan_id,title,due_at,status,notes,completed_at,created_at,updated_at,reminder_id,"
                "assessment_id,review_quality,interval_days,ease_factor,repetitions) "
                "VALUES(?,?,?, ?,?,'SCHEDULED','',NULL,?,?,?,?,?,?,?,?)",
                (
                    revision_id, assessment["skill_id"], assessment["plan_id"], title,
                    due_at, now, now, reminder_id, assessment_id, quality, interval, ease, repetitions,
                ),
            )
            conn.execute(
                "INSERT INTO learning_review_state(skill_id,repetitions,interval_days,ease_factor,last_assessment_id,next_due_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?) ON CONFLICT(skill_id) DO UPDATE SET "
                "repetitions=excluded.repetitions,interval_days=excluded.interval_days,ease_factor=excluded.ease_factor,"
                "last_assessment_id=excluded.last_assessment_id,next_due_at=excluded.next_due_at,updated_at=excluded.updated_at",
                (skill["id"], repetitions, interval, ease, assessment_id, due_at, now),
            )
            revision_event = self._events.append_in_transaction(
                conn,
                channel="system",
                event_type="learning.revision_scheduled",
                payload={
                    "revision_id": revision_id,
                    "assessment_id": assessment_id,
                    "skill_id": skill["id"],
                    "plan_id": assessment["plan_id"],
                    "reminder_id": reminder_id,
                    "quality": quality,
                    "interval_days": interval,
                    "repetitions": repetitions,
                },
            )

        if reminder_data:
            self._reminders.publish_created(
                reminder_id=reminder_data[0],
                due_at=reminder_data[1],
                project_id=reminder_data[2],
                created_by=actor,
                task_id=None,
                event=reminder_data[3],
            )
        if revision_event:
            self._events.publish(revision_event)
        return {
            "revision": self._revision_from_db(revision_id),
            "review": {
                "quality": quality,
                "repetitions": repetitions,
                "interval_days": interval,
                "ease_factor": ease,
                "next_due_at": due_at,
            },
            "created": True,
        }

    @staticmethod
    def _project_is_active(conn: Any, project_id: str | None) -> bool:
        if project_id is None:
            return True
        project = conn.execute("SELECT status FROM projects WHERE id=?", (project_id,)).fetchone()
        return bool(project and project["status"] == "ACTIVE")

    @staticmethod
    def _revision(conn: Any, revision_id: str) -> dict[str, Any]:
        row = conn.execute(
            "SELECT r.*,s.name AS skill_name,s.project_id FROM learning_revisions r "
            "JOIN learning_skills s ON s.id=r.skill_id WHERE r.id=?",
            (revision_id,),
        ).fetchone()
        return dict(row)

    def _revision_from_db(self, revision_id: str) -> dict[str, Any]:
        row = self._db.fetch_one(
            "SELECT r.*,s.name AS skill_name,s.project_id FROM learning_revisions r "
            "JOIN learning_skills s ON s.id=r.skill_id WHERE r.id=?",
            (revision_id,),
        )
        if row is None:
            raise NotFoundError("Learning revision not found", code="LEARNING_REVISION_NOT_FOUND")
        return dict(row)


def review_quality(score: int) -> int:
    """Map a saved 0–100 assessment score to recall quality 0–5."""
    if score < 35:
        return 0
    if score < 50:
        return 1
    if score < 65:
        return 2
    if score < 80:
        return 3
    if score < 90:
        return 4
    return 5


def suggested_skill_level(score: int) -> int:
    """Suggest a 0–5 skill band from the latest saved assessment score.

    The mapping intentionally matches the documented recall score bands. It is
    a read-only recommendation; it never overwrites the user's chosen level.
    """
    return review_quality(score)


def next_review_interval(
    *,
    repetitions: int,
    interval_days: int,
    ease_factor: float,
    quality: int,
) -> tuple[int, int, float]:
    """Return the SM-2 repetition count, next interval and updated ease."""
    difference = 5 - quality
    next_ease = round(max(1.3, ease_factor + (0.1 - difference * (0.08 + difference * 0.02))), 2)
    if quality < 3:
        return 0, 1, next_ease
    next_repetitions = repetitions + 1
    if next_repetitions == 1:
        next_interval = 1
    elif next_repetitions == 2:
        next_interval = 6
    else:
        next_interval = max(1, int(interval_days * next_ease + 0.5))
    return next_repetitions, next_interval, next_ease
