"""Migration 8: local opportunity records linked to project preparation plans."""

from __future__ import annotations

V8_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS opportunities (
        id                  TEXT PRIMARY KEY,
        kind                TEXT NOT NULL CHECK (kind IN ('INTERNSHIP','COMPETITION','LEARNING','PROGRAM','PROJECT')),
        title               TEXT NOT NULL,
        organization        TEXT NOT NULL DEFAULT '',
        source_url          TEXT NOT NULL UNIQUE,
        source_label        TEXT NOT NULL DEFAULT '',
        summary             TEXT NOT NULL DEFAULT '',
        deadline            TEXT,
        eligibility         TEXT NOT NULL DEFAULT '',
        relevance_score     INTEGER NOT NULL DEFAULT 50 CHECK (relevance_score BETWEEN 0 AND 100),
        status              TEXT NOT NULL DEFAULT 'SAVED' CHECK (status IN ('SAVED','ELIGIBLE','INELIGIBLE','APPLIED','IN_PROGRESS','CLOSED')),
        notes               TEXT NOT NULL DEFAULT '',
        project_id          TEXT REFERENCES projects(id) ON DELETE SET NULL,
        preparation_plan_id TEXT REFERENCES project_plans(id) ON DELETE SET NULL,
        created_by          TEXT NOT NULL,
        created_at          TEXT NOT NULL,
        updated_at          TEXT NOT NULL,
        CHECK (preparation_plan_id IS NULL OR project_id IS NOT NULL)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_opportunities_status_deadline ON opportunities(status,deadline)",
    "CREATE INDEX IF NOT EXISTS idx_opportunities_updated ON opportunities(updated_at DESC)",
]
