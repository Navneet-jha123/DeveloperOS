"""Migration 11: bounded sequential agent workflows."""

from __future__ import annotations

V11_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS agent_workflows (
        id              TEXT PRIMARY KEY,
        project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
        title           TEXT NOT NULL,
        workspace_path  TEXT NOT NULL,
        status          TEXT NOT NULL DEFAULT 'READY'
                        CHECK (status IN ('READY','WAITING_FOR_APPROVAL','RUNNING','PAUSED','COMPLETED')),
        session_id      TEXT,
        created_by      TEXT NOT NULL,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_agent_workflows_project ON agent_workflows(project_id,updated_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS agent_workflow_steps (
        id              TEXT PRIMARY KEY,
        workflow_id     TEXT NOT NULL REFERENCES agent_workflows(id) ON DELETE CASCADE,
        ordinal         INTEGER NOT NULL CHECK (ordinal BETWEEN 0 AND 9),
        title           TEXT NOT NULL,
        prompt          TEXT NOT NULL,
        agent           TEXT NOT NULL,
        status          TEXT NOT NULL DEFAULT 'PENDING'
                        CHECK (status IN ('PENDING','WAITING_FOR_APPROVAL','RUNNING','COMPLETED','FAILED')),
        attempt         INTEGER NOT NULL DEFAULT 0 CHECK (attempt >= 0),
        approval_id     TEXT REFERENCES approvals(id) ON DELETE SET NULL,
        execution_id    TEXT REFERENCES executions(id) ON DELETE SET NULL,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL,
        UNIQUE(workflow_id,ordinal)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_agent_workflow_steps_order ON agent_workflow_steps(workflow_id,ordinal)",
    "CREATE INDEX IF NOT EXISTS idx_agent_workflow_steps_execution ON agent_workflow_steps(execution_id)",
    """
    CREATE TABLE IF NOT EXISTS agent_workflow_attempts (
        id              TEXT PRIMARY KEY,
        step_id         TEXT NOT NULL REFERENCES agent_workflow_steps(id) ON DELETE CASCADE,
        ordinal         INTEGER NOT NULL CHECK (ordinal >= 1),
        status          TEXT NOT NULL
                        CHECK (status IN ('WAITING_FOR_APPROVAL','RUNNING','COMPLETED','FAILED','CANCELLED','INTERRUPTED','REJECTED','EXPIRED')),
        approval_id     TEXT REFERENCES approvals(id) ON DELETE SET NULL,
        execution_id    TEXT REFERENCES executions(id) ON DELETE SET NULL,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL,
        UNIQUE(step_id,ordinal)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_agent_workflow_attempts_step ON agent_workflow_attempts(step_id,ordinal)",
]
