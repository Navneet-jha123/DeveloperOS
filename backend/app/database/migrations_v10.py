"""Migration 10: learning revision schedules and skill assessments."""

from __future__ import annotations

V10_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS learning_revisions (
        id              TEXT PRIMARY KEY,
        skill_id        TEXT NOT NULL REFERENCES learning_skills(id) ON DELETE CASCADE,
        plan_id         TEXT REFERENCES learning_plans(id) ON DELETE SET NULL,
        step_id         TEXT REFERENCES learning_steps(id) ON DELETE SET NULL,
        title           TEXT NOT NULL,
        due_at          TEXT NOT NULL,
        status          TEXT NOT NULL DEFAULT 'SCHEDULED'
                        CHECK (status IN ('SCHEDULED','COMPLETED','SKIPPED')),
        notes           TEXT NOT NULL DEFAULT '',
        completed_at    TEXT,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_learning_revisions_due ON learning_revisions(status,due_at)",
    "CREATE INDEX IF NOT EXISTS idx_learning_revisions_skill ON learning_revisions(skill_id,due_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS learning_assessments (
        id              TEXT PRIMARY KEY,
        skill_id        TEXT NOT NULL REFERENCES learning_skills(id) ON DELETE CASCADE,
        plan_id         TEXT REFERENCES learning_plans(id) ON DELETE SET NULL,
        task_id         TEXT REFERENCES tasks(id) ON DELETE SET NULL,
        score           INTEGER NOT NULL CHECK (score BETWEEN 0 AND 100),
        summary         TEXT NOT NULL,
        assessed_at     TEXT NOT NULL,
        created_by      TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_learning_assessments_skill ON learning_assessments(skill_id,assessed_at DESC)",
]
