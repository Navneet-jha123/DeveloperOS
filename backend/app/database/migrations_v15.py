"""Migration 15: connect learning revision schedules to reminders."""

from __future__ import annotations

V15_STATEMENTS: list[str] = [
    "ALTER TABLE learning_revisions ADD COLUMN reminder_id TEXT REFERENCES reminders(id) ON DELETE SET NULL",
    "CREATE UNIQUE INDEX idx_learning_revisions_reminder ON learning_revisions(reminder_id) WHERE reminder_id IS NOT NULL",
]
