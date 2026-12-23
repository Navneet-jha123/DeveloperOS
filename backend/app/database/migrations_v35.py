"""Migration 35: add opt-in project context to workflow steps."""

from __future__ import annotations

V35_STATEMENTS: list[str] = [
    "ALTER TABLE agent_workflow_steps ADD COLUMN memory_ids TEXT NOT NULL DEFAULT '[]'",
    "ALTER TABLE agent_workflow_steps ADD COLUMN document_ids TEXT NOT NULL DEFAULT '[]'",
    "ALTER TABLE agent_workflow_steps ADD COLUMN auto_context INTEGER NOT NULL DEFAULT 0 CHECK(auto_context IN (0,1))",
]
