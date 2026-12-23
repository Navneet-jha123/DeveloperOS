"""Migration 5: project planning, isolated memory and learning records."""

from __future__ import annotations

V5_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS project_plans (
        id                      TEXT PRIMARY KEY,
        project_id              TEXT NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
        title                   TEXT NOT NULL,
        status                  TEXT NOT NULL DEFAULT 'DRAFT'
                                CHECK (status IN ('DRAFT','ACTIVE','COMPLETED','ARCHIVED')),
        objective               TEXT NOT NULL,
        evaluation              TEXT NOT NULL DEFAULT '',
        requirements            TEXT NOT NULL DEFAULT '[]',
        architecture            TEXT NOT NULL DEFAULT '',
        milestones              TEXT NOT NULL DEFAULT '[]',
        task_breakdown          TEXT NOT NULL DEFAULT '[]',
        task_breakdown_locked   INTEGER NOT NULL DEFAULT 0 CHECK (task_breakdown_locked IN (0,1)),
        created_by              TEXT NOT NULL,
        created_at              TEXT NOT NULL,
        updated_at              TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_project_plans_project ON project_plans(project_id, updated_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS project_memory (
        id              TEXT PRIMARY KEY,
        project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
        kind            TEXT NOT NULL CHECK (kind IN ('NOTE','DECISION','ARCHITECTURE','REFERENCE')),
        title           TEXT NOT NULL,
        content         TEXT NOT NULL,
        tags            TEXT NOT NULL DEFAULT '[]',
        source_uri      TEXT,
        created_by      TEXT NOT NULL,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL,
        archived_at     TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_project_memory_project ON project_memory(project_id, archived_at, updated_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS learning_skills (
        id              TEXT PRIMARY KEY,
        project_id      TEXT REFERENCES projects(id) ON DELETE RESTRICT,
        name            TEXT NOT NULL,
        level           INTEGER NOT NULL DEFAULT 0 CHECK (level BETWEEN 0 AND 5),
        notes           TEXT NOT NULL DEFAULT '',
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL,
        UNIQUE(project_id, name)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_learning_skills_project ON learning_skills(project_id, name)",
    """
    CREATE TABLE IF NOT EXISTS learning_plans (
        id              TEXT PRIMARY KEY,
        project_id      TEXT REFERENCES projects(id) ON DELETE RESTRICT,
        skill_id        TEXT REFERENCES learning_skills(id) ON DELETE SET NULL,
        title           TEXT NOT NULL,
        objective       TEXT NOT NULL,
        status          TEXT NOT NULL DEFAULT 'ACTIVE'
                        CHECK (status IN ('ACTIVE','PAUSED','COMPLETED','ARCHIVED')),
        target_date     TEXT,
        created_by      TEXT NOT NULL,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_learning_plans_project ON learning_plans(project_id, status, updated_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS learning_steps (
        id              TEXT PRIMARY KEY,
        plan_id         TEXT NOT NULL REFERENCES learning_plans(id) ON DELETE CASCADE,
        title           TEXT NOT NULL,
        description     TEXT NOT NULL DEFAULT '',
        resource_url    TEXT,
        due_at          TEXT,
        task_id         TEXT REFERENCES tasks(id) ON DELETE SET NULL,
        status          TEXT NOT NULL DEFAULT 'TODO'
                        CHECK (status IN ('TODO','IN_PROGRESS','COMPLETED','SKIPPED')),
        completed_at    TEXT,
        ordinal         INTEGER NOT NULL DEFAULT 0,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_learning_steps_plan ON learning_steps(plan_id, ordinal, created_at)",
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_plan_step_key
    ON tasks(json_extract(metadata, '$.plan_step_key'))
    WHERE json_type(metadata, '$.plan_step_key') IS NOT NULL
    """,
]
