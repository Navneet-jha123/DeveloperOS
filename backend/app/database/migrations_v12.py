"""Migration 12: link learning practice steps to central engine tasks."""

from __future__ import annotations

V12_STATEMENTS: list[str] = [
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_learning_steps_task ON learning_steps(task_id) WHERE task_id IS NOT NULL",
]
