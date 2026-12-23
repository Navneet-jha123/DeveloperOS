"""Migration 33: optional task-model policies on agent workflow steps."""

from __future__ import annotations

V33_STATEMENTS: list[str] = [
    "ALTER TABLE agent_workflow_steps ADD COLUMN model_task_type TEXT",
]
