"""Migration 19: support explicit task deadlines in the daily command view."""

from __future__ import annotations

V19_STATEMENTS: list[str] = [
    "ALTER TABLE tasks ADD COLUMN due_at TEXT",
    "CREATE INDEX idx_tasks_due_at ON tasks(due_at) WHERE due_at IS NOT NULL",
]
